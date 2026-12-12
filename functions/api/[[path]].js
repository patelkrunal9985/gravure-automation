// Cloudflare Pages Function — ERP proxy for Gravure Automation dashboard.
//
// The browser calls same-origin /api/... ; this function forwards the request
// server-to-server to the ERP, which removes the CORS problem in production
// exactly the way engine/proxy_server.py does locally.
//
// No credentials are stored here. The dashboard sends its own
// `Authorization: token <apiKey>:<apiSecret>` header from the user's Settings,
// and this function passes it through untouched.
//
// Protect the whole site with Cloudflare Access so only your team can reach it.

const ERP_ORIGIN = 'https://krunal.kreativgravures.com';

// Headers we are willing to forward to the ERP.
const FORWARD_REQUEST_HEADERS = ['authorization', 'accept', 'content-type', 'accept-language'];

// Response headers we are happy to relay back to the browser.
const RELAY_RESPONSE_HEADERS = ['content-type', 'content-disposition', 'content-encoding'];

export async function onRequest(context) {
  const { request } = context;
  const url = new URL(request.url);

  // Only proxy /api/* — everything else is handled by static assets.
  if (!url.pathname.startsWith('/api/')) {
    return context.next();
  }

  const target = ERP_ORIGIN + url.pathname + url.search;

  const headers = new Headers();
  for (const name of FORWARD_REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }
  headers.set('Accept', headers.get('Accept') || 'application/json');
  headers.set('User-Agent', 'gravure-v4-pages/1.0');

  const method = request.method.toUpperCase();
  const hasBody = method !== 'GET' && method !== 'HEAD';
  // Buffer the body rather than streaming it: Frappe payloads are small and
  // this avoids needing `duplex: 'half'` on the upstream fetch.
  const body = hasBody ? await request.arrayBuffer() : undefined;

  let erpResponse;
  try {
    erpResponse = await fetch(target, {
      method,
      headers,
      body,
      redirect: 'follow',
    });
  } catch (err) {
    return json({ error: 'ERP unreachable', detail: String(err && err.message ? err.message : err) }, 502);
  }

  const responseHeaders = new Headers();
  for (const name of RELAY_RESPONSE_HEADERS) {
    const value = erpResponse.headers.get(name);
    if (value) responseHeaders.set(name, value);
  }
  if (!responseHeaders.has('content-type')) {
    responseHeaders.set('content-type', 'application/json');
  }
  responseHeaders.set('Cache-Control', 'no-store');
  responseHeaders.set('X-Content-Type-Options', 'nosniff');

  return new Response(erpResponse.body, {
    status: erpResponse.status,
    statusText: erpResponse.statusText,
    headers: responseHeaders,
  });
}

function json(payload, status) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: {
      'content-type': 'application/json',
      'Cache-Control': 'no-store',
    },
  });
}
