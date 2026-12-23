// Forwards to the app, and pauses each HTML page just before the first avatar fallback.
// Usage: node pause-proxy.mjs <listen port> <app port> <pause ms>
import http from 'node:http';
const [listen, app, pause] = process.argv.slice(2).map(Number);
http.createServer((req, res) => {
    const up = http.request({ host: '127.0.0.1', port: app, path: req.url, method: req.method, headers: { ...req.headers, 'accept-encoding': 'identity' } }, (r) => {
        const headers = { ...r.headers };
        if (!(headers['content-type'] ?? '').startsWith('text/html')) { res.writeHead(r.statusCode, headers); r.pipe(res); return; }
        const chunks = [];
        r.on('data', (c) => chunks.push(c)).on('end', () => {
            const html = Buffer.concat(chunks);
            const at = [ 'data-slot="avatar-fallback"', 'data-avatar-fallback' ].map((m) => html.indexOf(m)).filter((i) => i >= 0).sort((a, b) => a - b)[0] ?? -1;
            delete headers['content-length'];
            res.writeHead(r.statusCode, headers);
            if (at < 0) { res.end(html); return; }
            const cut = html.lastIndexOf('<', at);
            res.write(html.subarray(0, cut));
            setTimeout(() => res.end(html.subarray(cut)), pause);
        });
    });
    up.on('error', (e) => { res.writeHead(502); res.end(String(e)); });
    req.pipe(up);
}).listen(listen, '127.0.0.1', () => console.log(`pause-proxy ${listen} -> ${app}, ${pause} ms`));
