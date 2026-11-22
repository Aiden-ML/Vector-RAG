const http = require('http');
const https = require('https');
const { spawn } = require('child_process');
const { URL } = require('url');

/**
 * On-demand lifecycle manager for resource-heavy optional services (e.g. Arize Phoenix,
 * Vector-RAG workers, heavy embedding/eval engines).
 *
 * Services stay in `sleeping` (0 RAM/CPU) until a user actually accesses them, wake up
 * automatically on the first request, and gracefully shut down again after `idleTimeoutMs`
 * of inactivity to release system resources.
 */
function probeHealth(healthUrl, timeoutMs = 1500) {
  return new Promise((resolve) => {
    try {
      const target = new URL(healthUrl);
      const client = target.protocol === 'https:' ? https : http;
      const req = client.get(
        {
          protocol: target.protocol,
          hostname: target.hostname,
          port: target.port || (target.protocol === 'https:' ? 443 : 80),
          path: target.pathname + target.search,
          timeout: timeoutMs,
        },
        (res) => {
          res.resume();
          resolve((res.statusCode || 500) < 500);
        },
      );
      req.on('error', () => resolve(false));
      req.on('timeout', () => {
        req.destroy();
        resolve(false);
      });
    } catch {
      resolve(false);
    }
  });
}

function stopProcessTree(child) {
  if (!child || child.killed || !child.pid) return;
  try {
    if (process.platform === 'win32') {
      spawn('taskkill', ['/PID', String(child.pid), '/T', '/F'], {
        stdio: 'ignore',
        windowsHide: true,
      });
    } else {
      child.kill('SIGTERM');
    }
  } catch {
    // ignore cleanup errors
  }
}

class OnDemandServiceManager {
  constructor(definitions = {}) {
    this.services = new Map();
    for (const [name, cfg] of Object.entries(definitions)) {
      this.services.set(name, {
        name,
        healthUrl: cfg.healthUrl,
        command: cfg.command || null,
        args: Array.isArray(cfg.args) ? cfg.args : [],
        cwd: cfg.cwd || process.cwd(),
        env: cfg.env || {},
        idleTimeoutMs: Number(cfg.idleTimeoutMs || process.env.SERVICE_IDLE_SLEEP_MS || 600_000),
        wakeTimeoutMs: Number(cfg.wakeTimeoutMs || 30_000),
        status: 'sleeping',
        lastActivityAt: 0,
        child: null,
        wakePromise: null,
        lastError: null,
      });
    }

    this._reaper = setInterval(() => this.reapIdleServices(), 30_000);
    if (typeof this._reaper.unref === 'function') {
      this._reaper.unref();
    }
  }

  touch(name) {
    const svc = this.services.get(name);
    if (svc) {
      svc.lastActivityAt = Date.now();
    }
  }

  getStatus(name) {
    const svc = this.services.get(name);
    if (!svc) return null;
    return {
      name: svc.name,
      status: svc.status,
      managed: Boolean(svc.command),
      idleTimeoutMs: svc.idleTimeoutMs,
      lastActivityAt: svc.lastActivityAt || null,
      lastError: svc.lastError,
    };
  }

  getAllStatuses() {
    const out = {};
    for (const name of this.services.keys()) {
      out[name] = this.getStatus(name);
    }
    return out;
  }

  async ensureAwake(name) {
    const svc = this.services.get(name);
    if (!svc) return false;
    svc.lastActivityAt = Date.now();

    if (await probeHealth(svc.healthUrl)) {
      svc.status = 'awake';
      svc.lastError = null;
      return true;
    }

    if (!svc.command) {
      svc.status = 'sleeping';
      svc.lastError = 'Service is not running and no auto-wake command is configured';
      return false;
    }

    if (svc.wakePromise) {
      return svc.wakePromise;
    }

    svc.status = 'waking';
    svc.lastError = null;
    svc.wakePromise = (async () => {
      try {
        const child = spawn(svc.command, svc.args, {
          cwd: svc.cwd,
          env: { ...process.env, ...svc.env },
          stdio: 'ignore',
          windowsHide: true,
        });
        svc.child = child;
        child.once('exit', () => {
          if (svc.child === child) {
            svc.child = null;
            if (svc.status !== 'waking') {
              svc.status = 'sleeping';
            }
          }
        });

        const deadline = Date.now() + svc.wakeTimeoutMs;
        while (Date.now() < deadline) {
          if (await probeHealth(svc.healthUrl)) {
            svc.status = 'awake';
            svc.lastActivityAt = Date.now();
            return true;
          }
          await new Promise((r) => setTimeout(r, 400));
        }

        svc.lastError = `Timed out waiting for ${svc.name} to become healthy`;
        stopProcessTree(child);
        svc.child = null;
        svc.status = 'sleeping';
        return false;
      } catch (err) {
        svc.lastError = err instanceof Error ? err.message : String(err);
        svc.status = 'sleeping';
        return false;
      } finally {
        svc.wakePromise = null;
      }
    })();

    return svc.wakePromise;
  }

  sleep(name) {
    const svc = this.services.get(name);
    if (!svc) return false;
    if (svc.child) {
      stopProcessTree(svc.child);
      svc.child = null;
    }
    svc.status = 'sleeping';
    return true;
  }

  reapIdleServices() {
    const now = Date.now();
    for (const svc of this.services.values()) {
      if (
        svc.child &&
        svc.status === 'awake' &&
        svc.idleTimeoutMs > 0 &&
        now - svc.lastActivityAt >= svc.idleTimeoutMs
      ) {
        this.sleep(svc.name);
      }
    }
  }

  shutdownAll() {
    clearInterval(this._reaper);
    for (const name of this.services.keys()) {
      this.sleep(name);
    }
  }
}

module.exports = {
  OnDemandServiceManager,
  probeHealth,
};
