// 每个回归脚本有自己的全局页面样本，必须在独立的 Node 进程里运行。
import { spawnSync } from 'node:child_process';
import { readdirSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const cwd = fileURLToPath(new URL('../../backend/', import.meta.url));
const scripts = readdirSync(cwd).filter(name => /^_test_.*\.js$/.test(name)).sort();
if (!scripts.length) throw new Error('找不到前端回归脚本');
const failed = [];
for (const script of scripts) {
    const run = spawnSync(process.execPath, [script], { cwd, encoding: 'utf8' });
    if (run.error || run.status !== 0) {
        failed.push(script);
        console.error(script, run.error || '', run.stdout, run.stderr);
    }
}
console.log(`前端回归脚本：${scripts.length - failed.length}/${scripts.length} 通过`);
if (failed.length) process.exitCode = 1;
