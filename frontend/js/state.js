// 跨功能共享的可变状态；各模块私有的状态留在模块内部。
export const projectState = {
    currentProjectId: null,
    workbenchProjectId: null,
    currentProject: null,
    currentPipelineReqId: null,
    thinkingESrc: null,
    currentChatSessionId: null,
    chatWsPersistReady: true,
    currentPipelineData: null,
    activeJobId: null,
};

export const modelSettingsState = {
    cliModelOptions: {},
};

export const extensionsState = {
    bundleTab: 'packs',
};

export const ticketState = {
    currentTimelineTicketId: null,
    showSecondaryLogs: false,
    lastTimelineItems: null,
    lastStageGroups: [],
    ticketFullscreen: false,
    ticketDrawerScrollRestoring: false,
    ticketProgressState: null,
};

export const activityState = {
    logPanelAutoScroll: true,
    logPanelCollapsed: false,
    logPanelNewCount: 0,
};

export const repoState = {
    activeTreeItem: null,
    repoList: { git: [], p4: [], other: [], repos: [] },
    repoVcsTab: 'git',
    repoCurrentKey: '',
    repoLoadedFor: '',
    workspaceRoots: [],
    repoForcePrimaryOnce: false,
};

export const chatState = {
    chatMode: 'global',
    chatPanelOpen: false,
    chatHistory: [],
    chatCurrentTicketId: null,
    chatCurrentTicketTitle: '',
    chatSending: false,
    activeSend: null,
    pendingMcpCards: [],
    cardSeq: 0,
    chatPendingImages: [],
    chatPendingDocs: [],
    chatSentDocs: {},
    chatFullscreen: false,
    streamAbortController: null,
    groupBoardMode: true,
    currentGroupSessionId: null,
    forceNewTopicNext: false,
    tasksTicketFilter: '',
    cliActiveTaskId: '',
    cliCurrentSession: null,
    runningMetricsProcessing: 0,
    chatFileTabs: [],
    chatHistoryIdx: -1,
    chatInputDraft: '',
    chatInputDraftAttachments: null,   // 首次按上键时的待发送附件，回到草稿时还原
    slashCommands: [],
    slashCommandsProjectId: '',
};

export const externalSessionsState = {
    esPaneEl: null,
    esPaneProject: '',
    esListScrollTop: 0,
    esOutputScrollTop: 0,
    esState: {
        projectId: '',            // 当前面板关联的项目
        sessions: [],             // 会话列表（API 返回的 summary 数组；内容搜索进行中时是命中子集）
        allSessions: [],          // 最近一次不带关键字拉到的完整列表，清空搜索时还原
        filtered: [],             // 搜索过滤后的子集，用于渲染列表
        activeSessionId: '',      // 当前右栏显示的会话 id
        searchQuery: '',          // 当前搜索关键字（下次 render 时据此过滤）
        serverSearched: false,    // 当前 sessions 已是服务端按正文过滤的结果
        searching: false,         // 正文搜索请求在飞
        rootsResolved: null,      // API 返回的 roots（空数组表示项目没设仓库路径）
        providerAvailable: true,  // API 返回的 provider_available
        showThinking: false,      // "显示思考"开关；默认关（Cursor 原生就隐藏，气泡列表更清爽）
    },
};
