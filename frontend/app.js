import { initLogPanel } from './js/agents.js';
import { api } from './js/api.js';
import { initChatBubbleContextMenu } from './js/chat-files.js';
import { _syncTopbarChatToggle, toggleChatFullscreen } from './js/chat-panel.js';
import { syncChatSessionInfo } from './js/chat-session-info.js';
import { initChatTurnNav } from './js/chat-turn-nav.js';
import { loadChatHistory, switchChatSession } from './js/chat-sessions.js';
import { scrollChatToBottom } from './js/commands.js';
import { checkLLMStatus } from './js/model-settings.js';
import { _chatLoadStale, _chatLoadStart, _updateChatPanelForContext, showProjectDetail } from './js/navigation.js';
import { loadProjects, refreshBoard } from './js/projects.js';
import { loadTicketList } from './js/requirements.js';
import { initTicketTrash } from './js/ticket-trash.js';
import { closeDrawer } from './js/ticket-artifacts.js';
import { adsShell, initProjectNameListener } from './js/shell.js';
import { chatState, projectState } from './js/state.js';

/**
 * AI 自动开发系统 — 前端核心逻辑
 * 工单管理看板 SPA
 */

const API = '/api';

// 刷新后恢复：上次项目 / 会话 / 是否全屏
const _CHAT_WS_KEYS = {
    projectId: 'ads.chat.lastProjectId',
    sessionId: 'ads.chat.lastSessionId',
    fullscreen: 'ads.chat.fullscreen',
};


function _readChatWorkspacePrefs() {
    try {
        return {
            projectId: localStorage.getItem(_CHAT_WS_KEYS.projectId) || null,
            sessionId: localStorage.getItem(_CHAT_WS_KEYS.sessionId) || null,
            fullscreen: localStorage.getItem(_CHAT_WS_KEYS.fullscreen) !== '0',
        };
    } catch {
        return { projectId: null, sessionId: null, fullscreen: true };
    }
}

function _persistChatWorkspace() {
    syncChatSessionInfo();
    if (!projectState.chatWsPersistReady) return;
    try {
        if (projectState.currentProjectId) localStorage.setItem(_CHAT_WS_KEYS.projectId, projectState.currentProjectId);
        else localStorage.removeItem(_CHAT_WS_KEYS.projectId);
        if (projectState.currentChatSessionId) localStorage.setItem(_CHAT_WS_KEYS.sessionId, projectState.currentChatSessionId);
        else localStorage.removeItem(_CHAT_WS_KEYS.sessionId);
        localStorage.setItem(_CHAT_WS_KEYS.fullscreen, (typeof chatState.chatFullscreen !== 'undefined' && chatState.chatFullscreen) ? '1' : '0');
    } catch {}
}

/** 刷新后恢复上次聊天页（项目 / 全局 + 会话 + 全屏） */
async function _restoreChatWorkspace() {
    const prefs = _readChatWorkspacePrefs();
    const initial = _chatLoadStart();
    projectState.chatWsPersistReady = false;
    try {
        let projectId = prefs.projectId;
        if (projectId) {
            try {
                const data = await api(`/projects/${projectId}`);
                if (_chatLoadStale(initial)) return;
                projectState.currentProject = data.project || data;
            } catch (e) {
                if (_chatLoadStale(initial)) return;
                console.warn('[chat] restore project missing, fallback global', projectId, e);
                projectId = null;
            }
        }

        // 先把全屏/右栏布局稳住，再加载会话。
        // 旧顺序是先 switchChatSession（滚到底）再 toggleChatFullscreen（appendChild 挪面板），
        // 滚动容器高度/归属一变，scrollTop 会被重置到顶部。
        if (projectId) {
            showProjectDetail(projectId, { deferHistory: true });
            if (prefs.fullscreen) {
                if (!chatState.chatFullscreen) toggleChatFullscreen();
            } else {
                try { adsShell.openRight({ tab: 'chat' }); } catch {}
            }
        } else {
            if (prefs.fullscreen && !chatState.chatFullscreen) toggleChatFullscreen();
            projectState.currentProjectId = null;
            projectState.currentProject = null;
            _updateChatPanelForContext({ deferHistory: true });
        }

        const restored = _chatLoadStart();
        if (prefs.sessionId && prefs.projectId === projectId) {
            try {
                await switchChatSession(prefs.sessionId);
            } catch (e) {
                if (_chatLoadStale(restored)) return;
                console.warn('[chat] restore session failed, use latest', e);
                await loadChatHistory();
            }
        } else {
            await loadChatHistory();
        }
        if (!_chatLoadStale(restored)) scrollChatToBottom({ settle: true });
    } finally {
        projectState.chatWsPersistReady = true;
        _persistChatWorkspace();
        // 恢复出来的可能是"面板已打开"，顶栏开关得跟着点亮
        try { _syncTopbarChatToggle(); } catch {}
        // 恢复期间盖住项目列表的启动遮罩，到这里再撤
        _dismissBootVeil();
    }
}

/** 撤掉 index.html 里的启动遮罩（#bootVeil） */
function _dismissBootVeil() {
    document.getElementById('bootVeil')?.remove();
}

// ==================== 工具函数 ====================

/**
 * 中文转拼音（简化版）
 * 将中文字符转换为拼音，用于生成英文路径
 */
function chineseToPinyin(text) {
    // 常用汉字拼音映射（简化版）
    const pinyinMap = {
        // 常见词组
        '我的游戏': 'my-game', '我的项目': 'my-project', '我的应用': 'my-app',
        '我的工具': 'my-tool', '我的助手': 'my-assistant',
        '在线游戏': 'online-game', '网络游戏': 'online-game', '手机游戏': 'mobile-game',
        '电商平台': 'eshop-mall', '网上商城': 'online-shop', '在线商城': 'online-store',
        '智能助手': 'smart-assistant', 'AI助手': 'ai-assistant', '人工智能': 'ai',
        '管理系统': 'management-system', '办公系统': 'office-system',
        '社交平台': 'social-platform', '社区论坛': 'community-forum',
        '教育平台': 'education-platform', '学习系统': 'learning-system',
        '医疗系统': 'medical-system', '健康平台': 'health-platform',
        '金融系统': 'finance-system', '支付平台': 'payment-platform',
        '视频平台': 'video-platform', '音乐平台': 'music-platform',
        '娱乐系统': 'entertainment-system', '游戏平台': 'game-platform',
        '数据分析': 'data-analysis', '数据平台': 'data-platform',
        '云服务': 'cloud-service', '云平台': 'cloud-platform',
        '移动应用': 'mobile-app', '网页应用': 'web-app',
        
        // 单字映射
        '我': 'wo', '的': 'de', '游戏': 'game', '项目': 'project',
        '系统': 'system', '平台': 'platform', '应用': 'app', '应用程序': 'application',
        '管理': 'manage', '管理': 'management', '商城': 'mall', '商城': 'shop',
        '博客': 'blog', '论坛': 'forum', '社区': 'community',
        '办公': 'office', '企业': 'enterprise', '学校': 'school',
        '医疗': 'medical', '医院': 'hospital', '健康': 'health',
        '金融': 'finance', '银行': 'bank', '支付': 'payment',
        '教育': 'education', '学习': 'learning', '培训': 'training',
        '娱乐': 'entertainment', '视频': 'video', '音乐': 'music',
        '社交': 'social', '聊天': 'chat', '通讯': 'communication',
        '工具': 'tool', '助手': 'assistant', '服务': 'service',
        '数据': 'data', '分析': 'analysis', '报表': 'report',
        '智能': 'smart', '智慧': 'wisdom', 'AI': 'ai', '人工智能': 'ai',
        '开发': 'dev', '测试': 'test', '运维': 'ops',
        '前端': 'frontend', '后端': 'backend', '全栈': 'fullstack',
        '移动': 'mobile', '网页': 'web', '桌面': 'desktop',
        '云': 'cloud', '服务器': 'server', '数据库': 'database',
        '用户': 'user', '客户': 'customer', '会员': 'member',
        '订单': 'order', '商品': 'product', '库存': 'inventory',
        '购物车': 'cart', '支付': 'pay', '结算': 'checkout',
        '登录': 'login', '注册': 'register', '认证': 'auth',
        '权限': 'permission', '角色': 'role', '菜单': 'menu',
        '设置': 'settings', '配置': 'config', '个人': 'profile',
        '消息': 'message', '通知': 'notification', '推送': 'push',
        '搜索': 'search', '筛选': 'filter', '排序': 'sort',
        '上传': 'upload', '下载': 'download', '导出': 'export',
        '导入': 'import', '打印': 'print', '预览': 'preview',
        '编辑': 'edit', '删除': 'delete', '添加': 'add',
        '创建': 'create', '更新': 'update', '保存': 'save',
        '取消': 'cancel', '确定': 'confirm', '提交': 'submit',
        '返回': 'back', '首页': 'home', '关于': 'about',
        '帮助': 'help', '文档': 'docs', '常见问题': 'faq',
        '联系': 'contact', '反馈': 'feedback', '建议': 'suggestion',
        '版本': 'version', '更新日志': 'changelog', '说明': 'readme',
        '协议': 'license', '隐私': 'privacy', '条款': 'terms',
        '团队': 'team', '公司': 'company', '品牌': 'brand',
        '产品': 'product', '解决方案': 'solution', '案例': 'case',
        '新闻': 'news', '活动': 'event', '公告': 'announcement',
        '首页': 'index', '列表': 'list', '详情': 'detail',
        '分类': 'category', '标签': 'tag', '评论': 'comment',
        '点赞': 'like', '收藏': 'favorite', '分享': 'share',
        '关注': 'follow', '粉丝': 'follower', '好友': 'friend',
        '群组': 'group', '频道': 'channel', '话题': 'topic',
        '帖子': 'post', '文章': 'article', '问答': 'qa',
        '任务': 'task', '日程': 'schedule', '提醒': 'reminder',
        '日历': 'calendar', '时钟': 'clock', '天气': 'weather',
        '地图': 'map', '定位': 'location', '导航': 'navigation',
        '相机': 'camera', '相册': 'gallery', '图片': 'image',
        '文件': 'file', '文件夹': 'folder', '压缩包': 'archive',
        '文档': 'document', '表格': 'spreadsheet', '演示': 'presentation',
        '音频': 'audio', '视频': 'video', '直播': 'live',
        '游戏': 'game', '竞技': 'esports', '休闲': 'casual',
        '角色': 'rpg', '动作': 'action', '策略': 'strategy',
        '射击': 'shooter', '赛车': 'racing', '体育': 'sports',
        '冒险': 'adventure', '解谜': 'puzzle', '模拟': 'simulation',
        '在线': 'online', '离线': 'offline', '多人': 'multiplayer',
        '单人': 'singleplayer', '合作': 'coop', '对战': 'pvp',
        '排行榜': 'rank', '成就': 'achievement', '奖励': 'reward',
        '道具': 'item', '装备': 'equipment', '技能': 'skill',
        '等级': 'level', '经验': 'exp', '金币': 'gold',
        '钻石': 'diamond', '点券': 'coupon', '商城': 'store',
        '充值': 'recharge', '签到': 'checkin', '活动': 'event',
        '任务': 'quest', '副本': 'dungeon', '世界': 'world',
        '地图': 'map', '场景': 'scene', '角色': 'character',
        '职业': 'class', '天赋': 'talent', '符文': 'rune',
        '装备': 'gear', '武器': 'weapon', '防具': 'armor',
        '饰品': 'accessory', '消耗品': 'consumable', '材料': 'material',
        '打造': 'craft', '合成': 'combine', '升级': 'upgrade',
        '强化': 'enhance', '觉醒': 'awaken', '转职': 'advance',
        '公会': 'guild', '联盟': 'alliance', '战队': 'team',
        '战场': 'battlefield', '竞技场': 'arena', '排位': 'ranked',
        '赛季': 'season', '段位': 'tier', '积分': 'points',
        '匹配': 'match', '排队': 'queue', '房间': 'room',
        '聊天': 'chat', '语音': 'voice', '表情': 'emoji',
        '动作': 'gesture', '动画': 'animation', '特效': 'effect',
        '音效': 'sound', '背景音乐': 'bgm', '界面': 'ui',
        '操作': 'control', '按键': 'keybind', '设置': 'settings',
        '选项': 'options', '帮助': 'help', '教程': 'tutorial',
        '新手': 'newbie', '引导': 'guide', '提示': 'hint',
        '提示框': 'tooltip', '对话框': 'dialog', '弹窗': 'modal',
        '按钮': 'button', '输入框': 'input', '下拉框': 'select',
        '复选框': 'checkbox', '单选框': 'radio', '开关': 'toggle',
        '滑块': 'slider', '进度条': 'progress', '加载': 'loading',
        '刷新': 'refresh', '返回': 'back', '退出': 'exit',
        '登录': 'login', '注册': 'signup', '找回密码': 'forgot',
        '账号': 'account', '密码': 'password', '邮箱': 'email',
        '手机': 'phone', '验证码': 'code', '短信': 'sms',
        '微信': 'wechat', '支付宝': 'alipay', 'QQ': 'qq'
    };

    let result = text.toLowerCase();
    // 先尝试匹配多字词
    for (const [chinese, pinyin] of Object.entries(pinyinMap)) {
        result = result.split(chinese).join(pinyin);
    }
    // 替换空格和特殊字符为连字符
    result = result.replace(/[\s\u4e00-\u9fa5，。！？、；：""''（）【】]+/g, '-');
    // 移除多余连字符
    result = result.replace(/-+/g, '-').replace(/^-|-$/g, '');
    // 如果没有结果，使用 base64 编码
    if (!result) {
        result = btoa(encodeURIComponent(text)).replace(/=/g, '');
    }
    return result;
}

/**
 * 根据项目名称生成本地仓库路径
 */
function generateLocalPath(projectName) {
    const englishName = chineseToPinyin(projectName);
    return `D:/Projects/${englishName}`;
}

// ==================== 初始化 ====================

export function initApp() {
    window.artAssetsBase = '/art-res/';
    document.addEventListener('DOMContentLoaded', () => {
        // 注入全局动画样式
        const _styleEl = document.createElement('style');
        _styleEl.textContent = `@keyframes spin{to{transform:rotate(360deg)}}@keyframes blink{0%,100%{opacity:0.2}50%{opacity:1}}`;
        document.head.appendChild(_styleEl);
        // 统一配置 marked（GFM + 换行）
        if (window.marked) {
            marked.use({ gfm: true, breaks: true });
        }
        checkLLMStatus();
        loadProjects();
        initLogPanel();
        initProjectNameListener();
        adsShell.init();
        initChatBubbleContextMenu();
        initChatTurnNav();
        initTicketTrash((ids, restored) => {
            if (!restored && ids.includes(window._currentDrawerTicket?.id)) closeDrawer({clear: true});
            refreshBoard();
            if (document.getElementById('tab-ticket-list')?.classList.contains('active')) loadTicketList();
        });
        // 刷新后恢复上次聊天页（项目/全局、会话、全屏）；无记录时默认全屏全局助手
        _restoreChatWorkspace().catch(e => {
            console.warn('[chat] restore workspace failed', e);
            _dismissBootVeil();
            if (!chatState.chatFullscreen) toggleChatFullscreen();
            chatState.chatPanelOpen = true;
            try { loadChatHistory(); } catch {}
        });
    });
}

export {
    API,
    _persistChatWorkspace,
    chineseToPinyin,
    generateLocalPath,
};
