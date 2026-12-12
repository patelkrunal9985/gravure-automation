// Build step for Cloudflare Pages.
//
// Source of truth is dashboard_v4.html at the repo root. This emits a clean
// static bundle in dist/ so Cloudflare never serves the Python engine,
// markdown plans, or sample files.

import { mkdir, copyFile, writeFile } from 'node:fs/promises';

await mkdir('dist', { recursive: true });

// The dashboard is the single page of the site.
await copyFile('dashboard_v4.html', 'dist/index.html');

// Security / privacy headers.
await writeFile(
  'dist/_headers',
  [
    '/*',
    '  X-Frame-Options: DENY',
    '  X-Content-Type-Options: nosniff',
    '  Referrer-Policy: no-referrer',
    '  Permissions-Policy: geolocation=(), microphone=(), camera=()',
    '  X-Robots-Tag: noindex, nofollow, noarchive',
    '',
  ].join('\n')
);

console.log('Built dist/index.html from dashboard_v4.html');
