// Accepts TCP connections on 127.0.0.1:443 and never answers: a stalled third-party host.
import net from 'node:net';
import fs from 'node:fs';
let n = 0;
net.createServer((s) => { s.on('error', () => {}); s.on('data', () => {}); fs.writeFileSync(process.env.BLACKHOLE_LOG, String(++n)); }).listen(443, '127.0.0.1');
