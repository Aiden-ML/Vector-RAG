import { createHash, randomBytes } from 'node:crypto';
import { Router } from 'express';
import { logger } from '@librechat/data-schemas';
import type { Request, RequestHandler, Response } from 'express';
import type { PasswordResetControllerDeps, PasswordResetResult } from './passwordReset';
import type { PasswordResetUpdate } from './passwordResetUpdate';
import { clearPendingEmailChanges } from './passwordReset';
import { createPasswordResetUpdate } from './passwordResetUpdate';
import { compareSecret, hashSecret } from './hashing';
import { createLimiter } from '~/middleware/limiter';
import { getSafeErrorMetadata } from '~/utils';

interface RecoveryAccount {
  _id: { toString(): string };
  provider?: string;
  password?: string;
  twoFactorEnabled?: boolean;
  totpSecret?: string | null;
  credentialsChangedAt?: Date | string | null;
  recoveryQuestions?: { questionId: string; answerHash: string }[];
  recoveryLastTotpStep?: number;
  recoveryGrantHash?: string | null;
  recoveryGrantExpiresAt?: Date | null;
  recoveryGrantBinding?: string | null;
}

type RecoveryUpdate = PasswordResetUpdate &
  Pick<
    RecoveryAccount,
    | 'recoveryQuestions'
    | 'recoveryLastTotpStep'
    | 'recoveryGrantHash'
    | 'recoveryGrantExpiresAt'
    | 'recoveryGrantBinding'
  >;

const RECOVERY_GRANT_LIFETIME_MS = 5 * 60 * 1000;
const clearedGrant = {
  recoveryGrantHash: null,
  recoveryGrantExpiresAt: null,
  recoveryGrantBinding: null,
};
const hashGrant = (grant: string) => createHash('sha256').update(grant).digest('hex');

/** Ties a grant to the account's recovery factors and the password revision verified at issuance. */
const bindGrant = (account: RecoveryAccount) =>
  hashGrant(
    JSON.stringify([
      account.credentialsChangedAt ?? null,
      account.twoFactorEnabled ?? false,
      account.totpSecret ?? null,
      account.recoveryQuestions?.map(({ questionId, answerHash }) => [questionId, answerHash]) ??
        [],
    ]),
  );

interface RecoveryDependencies {
  requirePreAuthTenantContext: RequestHandler;
  requireJwtAuth: RequestHandler;
  requireSameOrigin: RequestHandler;
  limiterCache: Parameters<typeof createLimiter>[0]['limiterCache'];
  removePorts: Parameters<typeof createLimiter>[0]['removePorts'];
  minimumPasswordLength: number;
  getTOTPSecret: (encrypted: string) => Promise<string | null>;
  getVerifiedTOTPStep: (secret: string, code: string) => Promise<number | null>;
  findUser: (
    query: { provider: string; email: string },
    select: string,
  ) => Promise<RecoveryAccount | null>;
  getUserById: (id: string, select: string) => Promise<RecoveryAccount | null>;
  updateUser: (
    id: string,
    update: RecoveryUpdate,
    guard: Record<string, unknown>,
    options?: { preserveExpiresAt: boolean },
  ) => Promise<RecoveryAccount | null>;
  deleteTokens: (query: { userId: string; type: string }) => Promise<unknown>;
  finishPasswordRecovery: (
    req: Request,
    res: Response,
    recover: PasswordResetControllerDeps['resetPassword'],
  ) => Promise<unknown>;
}

// The settings routes are guarded by the authenticated-user middleware before this is read.
const accountId = (req: Request) => (req.user as { id: string }).id;

/** Builds the local account recovery routes using the host's account and TOTP services. */
export function createAccountRecoveryRouter(deps: RecoveryDependencies): Router {
  const {
    requirePreAuthTenantContext,
    requireSameOrigin,
    requireJwtAuth,
    limiterCache,
    removePorts,
    minimumPasswordLength,
    getTOTPSecret,
    getVerifiedTOTPStep,
    findUser,
    getUserById,
    updateUser,
    deleteTokens,
    finishPasswordRecovery,
  } = deps;
  const router = Router();
  const QUESTION_IDS = Array.from({ length: 10 }, (_, index) => String(index + 1));
  const RECOVERY_FIELDS =
    'email provider twoFactorEnabled credentialsChangedAt +totpSecret +recoveryQuestions +recoveryLastTotpStep';
  const GRANT_FIELDS = `${RECOVERY_FIELDS} +recoveryGrantHash +recoveryGrantExpiresAt +recoveryGrantBinding`;
  const onlyLocal = { provider: 'local' };
  const limits = { limiterCache, removePorts };
  const normalize = (value: unknown) =>
    typeof value === 'string' ? value.normalize('NFKC').trim() : '';
  const normalizeEmail = (value: unknown) => normalize(value).toLowerCase();
  // Preserve the full normalized answer before sending it to bcrypt's 72-byte input.
  const digestAnswer = (answer: string) => createHash('sha256').update(answer).digest('base64');
  const isOtp = (value: unknown): value is string =>
    typeof value === 'string' && /^[0-9]{6}$/.test(value);
  const invalidProof = (res: Response) => res.status(400).json({ code: 'RECOVERY_PROOF_INVALID' });
  let dummyHash: Promise<string> | undefined;

  const ipLimiter = createLimiter(limits, {
    namespace: 'vector_recovery_ip',
    window: 10,
    max: 10,
  });
  const emailLimiter = createLimiter(limits, {
    namespace: 'vector_recovery_email',
    window: 10,
    max: 5,
    key: (req) =>
      createHash('sha256').update(normalizeEmail(req.body?.email).slice(0, 254)).digest('hex'),
  });
  const resetLimiter = createLimiter(limits, {
    namespace: 'vector_recovery_redeem',
    window: 10,
    max: 10,
  });
  const settingsLimiter = createLimiter(limits, {
    namespace: 'vector_recovery_settings',
    window: 10,
    max: 8,
    key: (req) => accountId(req),
  });

  /** Validates an exact number of different preset questions with bounded answer phrases. */
  function readAnswers(value: unknown, count: number) {
    if (!Array.isArray(value) || value.length !== count) {
      return null;
    }
    const answers = value.map((item) => ({
      questionId: item?.questionId,
      answer:
        typeof item?.answer === 'string' && item.answer.length <= 128 ? normalize(item.answer) : '',
    }));
    if (
      new Set(answers.map(({ questionId }) => questionId)).size !== count ||
      new Set(answers.map(({ answer }) => answer)).size !== count ||
      answers.some(
        ({ questionId, answer }) => !QUESTION_IDS.includes(questionId) || answer.length < 12,
      )
    ) {
      return null;
    }
    return answers;
  }

  async function getOtpStep(user: RecoveryAccount | null, code: string) {
    const secret =
      user?.twoFactorEnabled && user.totpSecret && (await getTOTPSecret(user.totpSecret));
    const step = await getVerifiedTOTPStep(secret || 'JBSWY3DPEHPK3PXP', code);
    return secret ? step : null;
  }

  const withSafeErrors =
    (handler: (req: Request, res: Response) => Promise<unknown>): RequestHandler =>
    async (req, res) => {
      try {
        return await handler(req, res);
      } catch (error) {
        logger.error('[authRecovery]', getSafeErrorMetadata(error));
        return res.status(500).json({ code: 'RECOVERY_UNAVAILABLE' });
      }
    };

  router.use((_req, res, next) => {
    res.set('Cache-Control', 'no-store');
    next();
  });

  router.get(
    '/settings',
    requireJwtAuth,
    withSafeErrors(async (req, res) => {
      const account = await getUserById(
        accountId(req),
        'provider twoFactorEnabled +recoveryQuestions',
      );
      return res.json({
        eligible: account?.provider === 'local',
        authenticatorEnabled: account?.twoFactorEnabled === true,
        questionIds: account?.recoveryQuestions?.map(({ questionId }) => questionId) ?? [],
      });
    }),
  );

  /** Replace all three recovery answers after rechecking the current password and any active 2FA. */
  router.put(
    '/settings',
    requireSameOrigin,
    requireJwtAuth,
    settingsLimiter,
    withSafeErrors(async (req, res) => {
      const { password, otp } = req.body ?? {};
      const answers = readAnswers(req.body?.answers, 3);
      if (
        !answers ||
        typeof password !== 'string' ||
        password.length < 1 ||
        password.length > 128
      ) {
        return invalidProof(res);
      }
      const account = await getUserById(accountId(req), `${RECOVERY_FIELDS} +password`);
      if (
        account?.provider !== 'local' ||
        !account.password ||
        !(await compareSecret(password, account.password))
      ) {
        return invalidProof(res);
      }
      if (account.twoFactorEnabled && (!isOtp(otp) || (await getOtpStep(account, otp)) === null)) {
        return invalidProof(res);
      }
      const recoveryQuestions = await Promise.all(
        answers.map(async ({ questionId, answer }) => ({
          questionId,
          answerHash: `sha256:${await hashSecret(digestAnswer(answer))}`,
        })),
      );
      const updated = await updateUser(
        accountId(req),
        { recoveryQuestions, ...clearedGrant },
        {
          ...onlyLocal,
          password: account.password,
          totpSecret: account.totpSecret ?? null,
          twoFactorEnabled: account.twoFactorEnabled,
          credentialsChangedAt: account.credentialsChangedAt ?? null,
        },
        { preserveExpiresAt: true },
      );
      return updated ? res.sendStatus(204) : invalidProof(res);
    }),
  );

  /** Verify one enrolled recovery method and issue an expiring, reset-only credential. */
  router.post(
    '/verify',
    requirePreAuthTenantContext,
    requireSameOrigin,
    ipLimiter,
    emailLimiter,
    withSafeErrors(async (req, res) => {
      const { method, otp } = req.body ?? {};
      const email = normalizeEmail(req.body?.email);
      const answers = method === 'questions' ? readAnswers(req.body?.answers, 2) : null;
      if (
        email.length > 254 ||
        !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) ||
        !(answers || (method === 'authenticator' && isOtp(otp)))
      ) {
        return invalidProof(res);
      }
      const account = await findUser({ ...onlyLocal, email }, RECOVERY_FIELDS);
      const guard: Record<string, unknown> = {
        ...onlyLocal,
        email,
        credentialsChangedAt: account?.credentialsChangedAt ?? null,
        twoFactorEnabled: account?.twoFactorEnabled ?? false,
        totpSecret: account?.totpSecret ?? null,
        recoveryQuestions: account?.recoveryQuestions ?? null,
      };
      const update: RecoveryUpdate = {};
      if (answers) {
        dummyHash ??= hashSecret(randomBytes(32).toString('hex'));
        const fallback = await dummyHash;
        const matches = await Promise.all(
          answers.map(async ({ questionId, answer }) => {
            const stored = account?.recoveryQuestions?.find(
              (item) => item.questionId === questionId,
            );
            const hash = stored?.answerHash;
            const correct =
              hash && !hash.startsWith('sha256:')
                ? await compareSecret(answer, hash)
                : await compareSecret(digestAnswer(answer), hash?.slice(7) ?? fallback);
            return stored && correct;
          }),
        );
        if (account?.recoveryQuestions?.length !== 3 || !matches.every(Boolean)) {
          return invalidProof(res);
        }
      } else {
        const step = await getOtpStep(account, otp);
        if (!account || step === null || step <= (account.recoveryLastTotpStep ?? -1)) {
          return invalidProof(res);
        }
        guard.recoveryLastTotpStep = account.recoveryLastTotpStep ?? null;
        update.recoveryLastTotpStep = step;
      }

      if (!account) {
        return invalidProof(res);
      }
      const grant = randomBytes(32).toString('base64url');
      const expiresAt = new Date(Date.now() + RECOVERY_GRANT_LIFETIME_MS);
      const issued = await updateUser(
        String(account._id),
        {
          ...update,
          recoveryGrantHash: hashGrant(grant),
          recoveryGrantExpiresAt: expiresAt,
          recoveryGrantBinding: bindGrant(account),
        },
        guard,
        { preserveExpiresAt: true },
      );
      return issued ? res.json({ grant, expiresAt: expiresAt.getTime() }) : invalidProof(res);
    }),
  );

  /** Redeems the grant atomically with the password write and retires the old credentials. */
  router.post(
    '/reset',
    requirePreAuthTenantContext,
    requireSameOrigin,
    resetLimiter,
    withSafeErrors(async (req, res) => {
      const { grant, password } = req.body ?? {};
      const email = normalizeEmail(req.body?.email);
      const invalidGrant = () => res.status(400).json({ code: 'RECOVERY_GRANT_INVALID' });
      if (typeof grant !== 'string' || !/^[\w-]{43}$/.test(grant) || email.length > 254) {
        return invalidGrant();
      }
      if (
        typeof password !== 'string' ||
        password.length < minimumPasswordLength ||
        password.length > 128
      ) {
        return res.status(400).json({ code: 'RECOVERY_PASSWORD_INVALID' });
      }
      const account = await findUser({ ...onlyLocal, email }, GRANT_FIELDS);
      const grantHash = hashGrant(grant);
      if (
        !account ||
        account.recoveryGrantHash !== grantHash ||
        !account.recoveryGrantExpiresAt ||
        account.recoveryGrantExpiresAt.getTime() <= Date.now() ||
        account.recoveryGrantBinding !== bindGrant(account)
      ) {
        return invalidGrant();
      }
      const userId = String(account._id);
      req.body = { userId, password };
      return finishPasswordRecovery(req, res, async (): Promise<PasswordResetResult> => {
        const fields = createPasswordResetUpdate(await hashSecret(password));
        const changed = await updateUser(
          userId,
          { ...fields, ...clearedGrant },
          {
            ...onlyLocal,
            email,
            credentialsChangedAt: account.credentialsChangedAt ?? null,
            twoFactorEnabled: account.twoFactorEnabled ?? false,
            totpSecret: account.totpSecret ?? null,
            recoveryQuestions: account.recoveryQuestions ?? null,
            recoveryGrantHash: grantHash,
            recoveryGrantExpiresAt: { $gt: new Date() },
          },
        );
        if (!changed) {
          return { ok: false };
        }
        await clearPendingEmailChanges({ deleteTokens }, userId);
        return {
          ok: true,
          tokenConsumed: true,
          email,
          credentialsChangedAt: changed.credentialsChangedAt,
        };
      });
    }),
  );

  return router;
}
