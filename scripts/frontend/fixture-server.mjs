// 只提供 frontend 下的静态文件和固定样本，未连接业务后端。
import { createServer } from 'node:http';
import { execFileSync } from 'node:child_process';
import { readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import { resolve, sep, extname } from 'node:path';

const root = fileURLToPath(new URL('../../frontend/', import.meta.url));
// Exercise the exact production import map without loading FastAPI, settings or the database.
const renderIndex = [
    'import sys',
    'from pathlib import Path',
    'from services.frontend_assets import versioned_index',
    'sys.stdout.buffer.write(versioned_index(Path(sys.argv[1])).read_bytes())',
].join('; ');
const page = execFileSync('python', ['-c', renderIndex, resolve(root, 'index.html')], {
    cwd: resolve(root, '../backend'), windowsHide: true, maxBuffer: 2 * 1024 * 1024,
});
const project = { id: 'smoke-p', name: '离线示例项目', traits: [], description: '项目看板回归样本' };
const ticket = {
    id: 'TK-000001', project_id: project.id, title: '检查工单抽屉', status: 'pending',
    priority: 2, description: '抽屉详情的独立样本文字', dependencies: '[]', logs: [], artifacts: [],
};
const dates = { start: '2026-11-24', end: '2026-11-28' };
const roadmapFixture = {
    time_range: dates, milestones: [], summary: { total_requirements: 1, total_tickets: 1 },
    unassigned_requirements: [{
        id: "req-'example", title: "Alice's <plan> & review", milestone_id: 'removed', phase: 'planned',
        progress: 0, priority: 'medium', ticket_count: 1, ...dates,
        tickets: [{ ...ticket, phase: 'planned', ...dates }],
    }],
};
const projectPath = '/api/projects/' + project.id;
const fixtures = new Map([
    ['/api/projects', { projects: [project] }], [projectPath, project],
    [projectPath + '/roadmap', roadmapFixture],
    [projectPath + '/board', { board: { pending: [ticket] } }],
    [projectPath + '/tickets/' + ticket.id, ticket],
    ['/api/chat/sessions', { id: 'smoke-session', sessions: [] }],
    ['/api/agents', { agents: [] }],
]);
const types = { '.html': 'text/html', '.js': 'text/javascript', '.mjs': 'text/javascript', '.css': 'text/css', '.svg': 'image/svg+xml' };

createServer(async (req, res) => {
    const path = new URL(req.url, 'http://localhost').pathname;
    const send = (status, type, body) => {
        res.writeHead(status, { 'Content-Type': type + '; charset=utf-8', 'Cache-Control': 'no-store' });
        res.end(body);
    };
    try {
        if (path === '/api/chat/stream' && req.method === 'POST') {
            const chunks = [];
            for await (const chunk of req) chunks.push(chunk);
            const { message } = JSON.parse(Buffer.concat(chunks).toString());
            if (!message) return send(400, 'application/json', '{}');
            const reply = '离线已收到：' + message;
            const event = (type, data) => 'event: ' + type + '\ndata: ' + JSON.stringify(data) + '\n\n';
            return send(200, 'text/event-stream', event('text_delta', { delta: reply }) + event('message_done', { reply }));
        }
        if (req.headers.accept === 'text/event-stream') return send(204, 'text/event-stream', '');
        if (path.startsWith('/api/')) return send(200, 'application/json', JSON.stringify(fixtures.get(path) ?? {}));
        if (path === '/app' || path.startsWith('/app/')) {
            // CI 与本地测试均可断网运行，禁止任何真实 CDN 或外部请求。
            res.setHeader('Content-Security-Policy', "default-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; script-src-attr 'none'; connect-src 'self'");
            return send(200, 'text/html', page);
        }
        if (path.startsWith('/static/')) {
            const file = resolve(root, decodeURIComponent(path.slice(8)));
            if (file.startsWith(resolve(root) + sep) && types[extname(file)]) {
                return send(200, types[extname(file)], await readFile(file));
            }
        }
    } catch { /* 缺少资源或请求格式不符 */ }
    send(404, 'text/plain', 'Not found');
}).listen(Number(process.env.ADS_SMOKE_PORT || 4179), '127.0.0.1');
