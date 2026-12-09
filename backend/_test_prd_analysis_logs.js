/**
 * PRD 分析要有进度日志，看板轮询不能刷屏
 *   cd backend && node _test_prd_analysis_logs.js
 */
const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..');
const app = require('../scripts/frontend/sources.cjs').readModuleSource().replace(/\r\n/g, '\n');
const backend = name => fs.readFileSync(path.join(root, 'backend', name), 'utf8').replace(/\r\n/g, '\n');
const flow = backend('orchestration/requirement_pipeline.py');
const poller = backend('orchestration/polling.py');
const requirements = backend('repositories/requirements.py');
const product = fs.readFileSync(path.join(root, 'backend/agents/product.py'), 'utf8').replace(/\r\n/g, '\n');

let pass = 0, fail = 0;
function check(name, cond, detail = '') {
    if (cond) { pass++; console.log(`[OK] ${name}${detail ? ' -- ' + detail : ''}`); }
    else { fail++; console.log(`[FAIL] ${name}${detail ? ' -- ' + detail : ''}`); }
}

check('分析中的心跳不改变 analyzing 状态', flow.includes('"heartbeat", "analyzing", "analyzing"'));
check('中断的 analyzing 会续跑', poller.includes('def resume_stuck_analyses(') && poller.includes('await requirements_repo.analyzing(db)') &&
      requirements.includes("status = 'analyzing'") && poller.includes('orch.handle_requirement(row["project_id"], rid)'));
check('ProductAgent 拆单前有 on_step', product.includes('on_step') && product.includes('正在调用 LLM 拆单'));
check('看板 GET 不进实时日志', app.includes('function _isNoisyApiLog') && app.includes('/(board|health|metrics|hooks\\/status)'));
check('刷新 pipeline 不关掉正在看的 Job 日志', app.includes('keepJobLog') && app.includes('_ensurePipelineProgressPoll'));

console.log(`\n${pass} passed, ${fail} failed`);
process.exit(fail ? 1 : 0);
