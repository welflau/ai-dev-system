import { _renderAgentDetailList, filterLogPanel, showToast } from '../agents.js';
import { closeAutomationModal } from '../automation.js';
import { handleChatDragLeave, handleChatDragOver, handleChatDrop, handleFileInputChange } from '../chat-panel.js';
import { loadMemoryPanel } from '../chat-sessions.js';
import { _tasksPanelResizeStart, _tasksSearch } from '../chat-thinking.js';
import { _onChatInputChange, autoResizeChatInput, handleChatKeydown } from '../commands.js';
import { loadBugs } from '../delivery.js';
import { uploadCustomSkill } from '../extension-search.js';
import { loadPluginList, onPackScopeChange } from '../extensions.js';
import { onCLITypeChange, onLLMFormatChange, showAgentLlmConfigModal, togglePasswordVisibility } from '../model-settings.js';
import { searchArtAssets, switchTab } from '../navigation.js';
import { closePermissionModal, filterGlobalLogPanel } from '../observability.js';
import { closeGlobalChatTraceModal, loadChatTraceDetail, loadGlobalChatTraceDetail, toggleExpandJobs } from '../pipeline.js';
import { applyPresetToTraits, copyToClipboard, toggleAddRemote } from '../project-settings.js';
import {
    boardDragOver, boardDrop, handleDocDragLeave, handleDocDragOver, handleDocDrop,
    handleDocFileSelect, handleImportTypeChange, refreshBoard,
} from '../projects.js';
import { loadTicketGraph, loadTicketList } from '../requirements.js';
import { loadKnowledgeIndexBrowser, showKnowledgeEditor, toggleAgentTools } from '../settings.js';
import { adsShell } from '../shell.js';
import { projectState } from '../state.js';
import { _repoSearchInput, switchRepoBranch } from '../workspace-files.js';

/** 需要页面状态、事件目标或控件本身的静态交互。名字只登记一次，不解释 HTML 里的代码。 */
function pageControlHandlers() {
    return {
        dismissPermission: (e, el) => { if (e.target === el) closePermissionModal(); },
        dismissChatTrace: (e, el) => { if (e.target === el) closeGlobalChatTraceModal(); },
        dismissAutomation: (e, el) => { if (e.target === el) closeAutomationModal(); },
        focusPage: () => adsShell.focusPage(),
        toggleRight: () => adsShell.toggleRight(),
        rightTab: (_, el) => adsShell.setRightTab(el.dataset.uiArg),
        rightSplit: () => adsShell.toggleRightSplit(),
        openRemote: (_, el) => toggleAddRemote(el),
        cancelRemote: () => toggleAddRemote(document.querySelector('.add-remote-toggle')),
        copyRepoPath: () => copyToClipboard(document.getElementById('settingsRepoPath').value),
        projectFlow: () => projectState.currentProjectId ? switchTab('flow') : showToast('请先进入项目', 'info'),
        searchKnowledge: () => loadKnowledgeIndexBrowser({ resetOffset: true }),
        editProjectKnowledge: () => showKnowledgeEditor('project', projectState.currentProjectId),
        assistantModel: e => { e.stopPropagation(); showAgentLlmConfigModal('ChatAssistant'); },
        focusChatInput: (e, el) => { if (e.target === el) document.getElementById('chatInput')?.focus(); },
        pickDocument: () => document.getElementById('docFileInput').click(),
        toggleFieldVisibility: (_, el) => togglePasswordVisibility(el.dataset.uiArg, el),
    };
}

// 只绑定初始页面里的表单、拖放区和键盘操作，动态生成的内容不在登记表内。
function pageInputHandlers() {
    return {
        loadGlobalChatTraceDetail: () => loadGlobalChatTraceDetail(),
        filterGlobalLogPanel: () => filterGlobalLogPanel(),
        refreshBoard: () => refreshBoard(),
        boardDragOver: e => boardDragOver(e),
        dropTicket: (e, el) => boardDrop(e, el.dataset.status),
        loadTicketList: () => loadTicketList(),
        loadTicketGraph: () => loadTicketGraph(),
        loadBugs: () => loadBugs(),
        _repoSearchInput: (_e, el) => _repoSearchInput(el.value),
        switchRepoBranch: (_e, el) => switchRepoBranch(el.value),
        toggleExpandJobs: () => toggleExpandJobs(),
        loadChatTraceDetail: () => loadChatTraceDetail(),
        applyPresetToTraits: (_e, el) => applyPresetToTraits(el.value),
        toggleAgentTools: (_e, el) => toggleAgentTools(el.checked),
        uploadCustomSkill: (_e, el) => uploadCustomSkill(el),
        onPackScopeChange: () => onPackScopeChange(),
        loadPluginList: () => loadPluginList(),
        submitKnowledgeSearch: e => { if (e.key === 'Enter') loadKnowledgeIndexBrowser({resetOffset:true}); },
        searchKnowledgeList: () => loadKnowledgeIndexBrowser({resetOffset:true}),
        searchArtAssets: () => searchArtAssets(),
        filterLogPanel: () => filterLogPanel(),
        loadMemoryPanel: (_e, el) => loadMemoryPanel(el.value),
        _tasksSearch: (_e, el) => _tasksSearch(el.value),
        _tasksPanelResizeStart: e => _tasksPanelResizeStart(e),
        handleChatDragOver: e => handleChatDragOver(e),
        handleChatDragLeave: e => handleChatDragLeave(e),
        handleChatDrop: e => handleChatDrop(e),
        handleFileInputChange: e => handleFileInputChange(e),
        handleChatKeydown: e => handleChatKeydown(e),
        editChat: (_e, el) => { autoResizeChatInput(); _onChatInputChange(el.value); },
        handleDocDragOver: e => handleDocDragOver(e),
        handleDocDragLeave: e => handleDocDragLeave(e),
        handleDocDrop: e => handleDocDrop(e),
        handleDocFileSelect: e => handleDocFileSelect(e),
        handleImportTypeChange: () => handleImportTypeChange(),
        onLLMFormatChange: (_e, el) => onLLMFormatChange(el.value),
        onCLITypeChange: (_e, el) => onCLITypeChange(el.value),
        _renderAgentDetailList: () => _renderAgentDetailList(),
    };
}

export {
    pageControlHandlers,
    pageInputHandlers,
};
