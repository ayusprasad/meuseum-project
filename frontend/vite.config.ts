import { defineConfig, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';
import { existsSync, readFileSync } from 'node:fs';

const https =
  process.env.VITE_HTTPS_KEY && process.env.VITE_HTTPS_CERT
    ? { key: readFileSync(process.env.VITE_HTTPS_KEY), cert: readFileSync(process.env.VITE_HTTPS_CERT) }
    : undefined;
const backend = process.env.VITE_BACKEND_URL || 'http://127.0.0.1:8000';

function clientIpFromReq(req: { socket?: { remoteAddress?: string } }): string {
  const raw = req.socket?.remoteAddress || '';
  return raw.startsWith('::ffff:') ? raw.slice(7) : raw;
}

function makeProxy(target: string, isHttps: boolean) {
  const configure = (proxy: any) => {
    proxy.on('proxyReq', (proxyReq: any, req: any) => {
      const clientIp = clientIpFromReq(req);
      proxyReq.removeHeader('x-forwarded-for');
      proxyReq.removeHeader('x-real-ip');
      if (clientIp) {
        proxyReq.setHeader('x-real-ip', clientIp);
        proxyReq.setHeader('x-forwarded-for', clientIp);
      }
      if (isHttps) {
        proxyReq.setHeader('x-forwarded-proto', 'https');
      }
      if (req.url?.startsWith('/api/chat') || req.url?.startsWith('/api/upload-and-ask') || req.url?.startsWith('/api/manager/scans/stream')) {
        // Keep SSE unbuffered and uncompressed across the proxy.
        proxyReq.removeHeader('accept-encoding');
      }
    });
    proxy.on('proxyRes', (proxyRes: any, req: any) => {
      const ct = String(proxyRes.headers['content-type'] || '');
      if (ct.includes('text/event-stream') || req.url?.startsWith('/api/chat') || req.url?.startsWith('/api/upload-and-ask') || req.url?.startsWith('/api/manager/scans/stream')) {
        proxyRes.headers['cache-control'] = 'no-cache, no-transform';
        proxyRes.headers['x-accel-buffering'] = 'no';
        delete proxyRes.headers['content-encoding'];
      }
    });
  };
  return {
    '/api': { target, changeOrigin: false, configure },
    '/media': { target, changeOrigin: false, configure },
  };
}

function attachSecurityMiddleware(server: any, isPreview: boolean) {
  server.middlewares.use((req: any, res: any, next: any) => {
    const urlPath = (req.url || '/').split('?')[0];
    const blockedPreview = /^\/(\.env|\.git|data|certs|logs|backups|scripts|backend|ingest|node_modules)(\/|$)/i.test(urlPath) || /\/\./.test(urlPath);
    const blockedDev = /^\/(\.env|\.git|data|certs|logs|backups|scripts|backend|ingest)(\/|$)/i.test(urlPath);
    if (isPreview ? blockedPreview : blockedDev) {
      res.statusCode = 404;
      res.end('Not found');
      return;
    }
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Referrer-Policy', 'strict-origin-when-cross-origin');
    res.setHeader('X-Frame-Options', 'SAMEORIGIN');
    res.setHeader('Permissions-Policy', 'camera=(self), microphone=(self)');
    if (isPreview && !urlPath.startsWith('/api/') && !urlPath.startsWith('/media/')) {
      res.setHeader(
        'Content-Security-Policy',
        "default-src 'self'; img-src 'self' data: blob:; media-src 'self' blob:; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; connect-src 'self'; script-src 'self'; object-src 'none'; base-uri 'self'; frame-ancestors 'self'"
      );
    }
    if (urlPath === '/rootCA.pem') {
      const caPath = process.env.LAN_ROOT_CA;
      if (caPath && existsSync(caPath)) {
        res.statusCode = 200;
        res.setHeader('Content-Type', 'application/x-pem-file');
        res.setHeader('Content-Disposition', 'attachment; filename="museum-guide-rootCA.pem"');
        res.setHeader('Cache-Control', 'no-store');
        res.end(readFileSync(caPath));
        return;
      }
      res.statusCode = 404;
      res.end('Root CA not available');
      return;
    }
    next();
  });
}

function lanSecurityAndCaPlugin(): Plugin {
  return {
    name: 'museum-lan-security-and-ca',
    configureServer(server) {
      attachSecurityMiddleware(server, false);
    },
    configurePreviewServer(server) {
      attachSecurityMiddleware(server, true);
    },
  };
}

const proxy = makeProxy(backend, Boolean(https));
// Keep the dedicated backend key file inaccessible through Vite's /@fs route.
const fs = { deny: ['.env', '.env.*', '*.{crt,pem,key}', '**/openai.local.env*', '**/data/**', '**/certs/**', '**/backups/**', '**/logs/**'] };
export default defineConfig({
  plugins: [react(), lanSecurityAndCaPlugin()],
  server: { https, proxy, fs },
  preview: { https, cors: false, proxy },
});
