import { clearLogPanel, closeModal, toggleAutoScroll, toggleLogPanel, toggleModalMaximize } from '../agents.js';
import {
    closeAutomationModal, selectAutoModel, showAddAutomationModal, submitAddAutomation,
    switchAutoFreq, toggleAutoModelDropdown, toggleAutoWorkspaceDropdown,
} from '../automation.js';
import { sendChatMessage } from '../chat-compose.js';
import {
    addChatSplitPane, openFileAttachment, setChatMode, toggleChatFullscreen, toggleChatMode,
    toggleChatPanel, toggleProjectSwitcher,
} from '../chat-panel.js';
import {
    deleteAllChatSessions, loadMemoryPanel, toggleChatHistory, toggleMemoryPanel,
    toggleSessionMaterials,
} from '../chat-sessions.js';
import {
    dismissChatSessionInfo, handleChatSessionInfoKey, reloadChatSessionInfo, toggleChatSessionInfo,
} from '../chat-session-info.js';
import {
    _clearOldCliTasks, _closeTasksSplitPane, _openTasksPanel, _refreshTasksPanel,
    _setTasksFilter, _toggleTasksHost,
} from '../chat-thinking.js';
import { loadDeliveryPage, showCreateBugModal, showCreateDirectTicketModal, submitBug } from '../delivery.js';
import {
    clearOpenSpecConsole, loadOpenSpecDashboard, loadOpenSpecStatus, loadProjectCommands,
    loadProjectHooks, loadProjectRules, loadProjectSkills, runOpenSpecCmd,
} from '../extension-search.js';
import {
    loadAdsPluginList, loadMCPStatus, loadPluginList, loadProjectPacks, loadUserPacks,
    switchBundleTab,
} from '../extensions.js';
import {
    closeGroupTabMenu, onNewChatClick, openGroupTabMenu, toggleForceNewTopic,
    toggleGroupMembersPanel,
} from '../group-chat.js';
import {
    openAgentLlmPicker, refreshCliModels, refreshLightAIKey, saveLLMConfig, showLLMConfigModal,
    switchAICfgTab, testLLMConnection, testLightAIConnection, testVideoConnection,
} from '../model-settings.js';
import { showProjectList, switchAgentConfigTab, switchGlobalPanel, switchTab, toggleGlobalSidebar } from '../navigation.js';
import {
    _loadAiGenTasksPanel, _loadAsyncTasksPanel, _loadProcessingPanel, clearGlobalLogPanel,
    closePermissionModal, showPermissionModal, toggleAiGenTasksPanel, toggleAsyncTasksPanel,
    toggleGlobalLogPanel, toggleHooksPanel, toggleProcessingPanel,
} from '../observability.js';
import {
    closeGlobalChatTraceModal, closeJobLogPanel, loadAgentMonitor, loadChatTrace,
    loadGlobalChatTrace, scrollToPipelineLogs, showGlobalChatTraceModal, switchJobLogTab,
} from '../pipeline.js';
import {
    addProjectTrait, addRemote, archiveProject, cancelEditRepoPath, deleteProject,
    discardSOPChanges, openStageEditorNew, refreshRepoStatus, reloadSOP, saveProjectSettings,
    saveProjectTraits, saveProjectUEConfig, saveRepoPath, saveSOPConfig, saveStageFromModal,
    startEditRepoPath, toggleNavGroup, toggleSOPEditMode,
} from '../project-settings.js';
import {
    analyzeProjectDocs, clearProjectDocs, createProject, importProject, selectImportLocalPath,
    selectImportRepoPath, showCreateProjectModal, showImportProjectModal,
} from '../projects.js';
import { loadTicketGraph, showCreateRequirementModal, submitRequirement, switchTicketListView } from '../requirements.js';
import { loadRoadmap, regenerateRoadmap, switchRoadmapView } from '../roadmap.js';
import {
    addScanPath, loadKnowledgeIndexBrowser, previewSync, showKnowledgeEditor,
    showProjectSkillMarketplace, showSystemSettingsModal, syncKnowledge, toggleAddScanPath,
} from '../settings.js';
import { selectLocalPath, toggleProjectSidebar } from '../shell.js';
import { closeDrawer, toggleDrawerDock, toggleTicketFullscreen } from '../ticket-artifacts.js';
import { jumpToActiveTimelineStep } from '../timeline.js';
import { loadRepoPage, switchRepoVcsTab, toggleGitLogPanel } from '../workspace-files.js';
import { bindStaticActions } from './actions.mjs';
import { pageControlHandlers, pageInputHandlers } from './page-context.js';

export function initPageControls() {
    const commands = {
        _clearOldCliTasks, _closeTasksSplitPane, _loadAiGenTasksPanel, _loadAsyncTasksPanel,
        _loadProcessingPanel, _openTasksPanel, _refreshTasksPanel, _setTasksFilter,
        _toggleTasksHost, addChatSplitPane, addProjectTrait, addRemote,
        addScanPath, analyzeProjectDocs, archiveProject, cancelEditRepoPath,
        clearGlobalLogPanel, clearLogPanel, clearOpenSpecConsole, clearProjectDocs,
        closeAutomationModal, closeDrawer, closeGlobalChatTraceModal, closeJobLogPanel,
        closeModal, closePermissionModal, createProject, deleteAllChatSessions,
        deleteProject, discardSOPChanges, importProject, jumpToActiveTimelineStep,
        loadAdsPluginList, loadAgentMonitor, loadChatTrace, loadDeliveryPage,
        loadGlobalChatTrace, loadKnowledgeIndexBrowser, loadMCPStatus, loadMemoryPanel,
        loadOpenSpecDashboard, loadOpenSpecStatus, loadPluginList, loadProjectCommands,
        loadProjectHooks, loadProjectPacks, loadProjectRules, loadProjectSkills,
        loadRepoPage, loadRoadmap, loadTicketGraph, loadUserPacks,
        onNewChatClick, openAgentLlmPicker, openFileAttachment, openStageEditorNew,
        previewSync, refreshCliModels, refreshLightAIKey, refreshRepoStatus,
        regenerateRoadmap, reloadSOP, runOpenSpecCmd, saveLLMConfig,
        saveProjectSettings, saveProjectTraits, saveProjectUEConfig, saveRepoPath,
        saveSOPConfig, saveStageFromModal, scrollToPipelineLogs, selectAutoModel,
        selectImportLocalPath, selectImportRepoPath, selectLocalPath, sendChatMessage,
        setChatMode, showAddAutomationModal, showCreateBugModal, showCreateDirectTicketModal,
        showCreateProjectModal, showCreateRequirementModal, showGlobalChatTraceModal, showImportProjectModal,
        showKnowledgeEditor, showLLMConfigModal, showPermissionModal, showProjectList,
        showProjectSkillMarketplace, showSystemSettingsModal, startEditRepoPath, submitAddAutomation,
        submitBug, submitRequirement, switchAICfgTab, switchAgentConfigTab,
        switchAutoFreq, switchBundleTab, switchGlobalPanel, switchJobLogTab,
        switchRepoVcsTab, switchRoadmapView, switchTab, switchTicketListView,
        syncKnowledge, testLLMConnection, testLightAIConnection, testVideoConnection,
        toggleAddScanPath, toggleAiGenTasksPanel, toggleAsyncTasksPanel, toggleAutoModelDropdown,
        toggleAutoScroll, toggleAutoWorkspaceDropdown, toggleChatFullscreen, toggleChatHistory,
        toggleChatMode, toggleChatPanel, toggleDrawerDock, toggleForceNewTopic,
        toggleGitLogPanel, toggleGlobalLogPanel, toggleGlobalSidebar, toggleHooksPanel,
        toggleLogPanel, toggleMemoryPanel, toggleModalMaximize, toggleNavGroup,
        toggleProcessingPanel, toggleProjectSidebar, toggleProjectSwitcher, toggleSOPEditMode,
        toggleSessionMaterials, toggleTicketFullscreen, dismissChatSessionInfo, reloadChatSessionInfo, toggleChatSessionInfo,
        toggleGroupMembersPanel,
    };
    bindStaticActions(document, new Map(Object.entries(commands)));
    // 群聊页签右键菜单；点别处 / 在别处右键 → 收起菜单（页签上的 contextmenu 已 stopPropagation）
    document.getElementById('chatModeGroup')?.addEventListener('contextmenu', openGroupTabMenu);
    document.addEventListener('click', closeGroupTabMenu);
    document.addEventListener('contextmenu', closeGroupTabMenu);
    document.getElementById('chatSessionInfo')?.addEventListener('keydown', handleChatSessionInfoKey);
    // 这些控件依赖 target/currentTarget 或必须在祖先接到事件前停止冒泡。
    const local = pageControlHandlers();
    for (const control of document.querySelectorAll('[data-ui-local]')) {
        const handler = local[control.dataset.uiLocal];
        if (typeof handler !== 'function') throw Error('未登记的控件：' + control.dataset.uiLocal);
        control.addEventListener('click', event => handler(event, control));
    }
    
    const formHandlers = pageInputHandlers();
    for (const type of ['change', 'input', 'keydown', 'dragover', 'dragleave', 'drop', 'mousedown']) {
        const attribute = 'data-ui-' + type;
        for (const control of document.querySelectorAll('[' + attribute + ']')) {
            const name = control.getAttribute(attribute);
            if (!Object.hasOwn(formHandlers, name)) throw Error('未登记的页面操作：' + name);
            control.addEventListener(type, event => formHandlers[name](event, control));
        }
    }
}
