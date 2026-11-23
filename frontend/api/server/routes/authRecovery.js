const {
  createAccountRecoveryRouter,
  limiterCache,
  removePorts,
  requirePreAuthTenantContext,
} = require('@librechat/api');
const { finishPasswordRecovery } = require('~/server/controllers/AuthController');
const { getTOTPSecret, getVerifiedTOTPStep } = require('~/server/services/twoFactorService');
const { findUser, getUserById, updateUser, deleteTokens } = require('~/models');
const { requireJwtAuth, requireSameOrigin } = require('~/server/middleware');

module.exports = createAccountRecoveryRouter({
  requirePreAuthTenantContext,
  requireJwtAuth,
  requireSameOrigin,
  limiterCache,
  removePorts,
  getTOTPSecret,
  getVerifiedTOTPStep,
  findUser,
  getUserById,
  updateUser,
  deleteTokens,
  finishPasswordRecovery,
  minimumPasswordLength: Math.max(8, Number(process.env.MIN_PASSWORD_LENGTH) || 8),
});
