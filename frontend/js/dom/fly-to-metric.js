/**
 * 新建 AI 任务的小动效：从任务卡位置飞一枚图标到顶栏「AI 任务」计数，
 * 计数先 +1（5s 轮询回来会以服务端为准）并弹跳一下提示有新任务。
 * 纯展示，不依赖任何业务模块，谁建任务谁调用。
 */

let _metricEl = null;

function _targetMetric() {
    if (!_metricEl || !_metricEl.isConnected) _metricEl = document.getElementById('metric-aigen');
    return _metricEl;
}

function _bumpMetric() {
    const metric = _targetMetric();
    if (!metric) return;
    const value = metric.querySelector('.metric-value');
    const current = parseInt(value?.textContent, 10);
    if (value && Number.isFinite(current)) value.textContent = String(current + 1);
    metric.classList.remove('metric-bump');
    void metric.offsetWidth; // 重启动画
    metric.classList.add('metric-bump');
    setTimeout(() => metric.classList.remove('metric-bump'), 700);
}

/**
 * 从 originRect（元素或矩形）飞一枚图标到顶栏「AI 任务」。
 * 用户开了"减少动态效果"时不飞，只做计数弹跳。
 */
export function flyToAiTasksMetric(origin, icon = '🎬') {
    const metric = _targetMetric();
    if (!metric) return;
    _bumpMetric();
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) return;

    const rect = origin instanceof Element ? origin.getBoundingClientRect() : origin;
    if (!rect || !Number.isFinite(rect.left)) return;

    const chip = document.createElement('div');
    chip.className = 'fly-to-metric-chip';
    chip.textContent = icon;
    chip.style.left = `${rect.left + rect.width / 2 - 11}px`;
    chip.style.top = `${rect.top + rect.height / 2 - 11}px`;
    document.body.appendChild(chip);

    const target = metric.getBoundingClientRect();
    const dx = target.left + target.width / 2 - (rect.left + rect.width / 2);
    const dy = target.top + target.height / 2 - (rect.top + rect.height / 2);
    const flight = chip.animate([
        { transform: 'translate(0, 0) scale(1)', opacity: 1 },
        { transform: `translate(${dx * 0.5}px, ${dy * 0.5 - 36}px) scale(1.05)`, opacity: 1, offset: 0.55 },
        { transform: `translate(${dx}px, ${dy}px) scale(0.35)`, opacity: 0.25 },
    ], { duration: 750, easing: 'cubic-bezier(.3, .7, .4, 1)' });
    flight.finished.finally(() => chip.remove()).catch(() => {});
}
