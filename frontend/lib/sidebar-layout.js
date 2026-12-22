import {
  AppWindow, Archive, BookUser, Bookmark, Bot, CalendarDays, Database, Files, FolderOpen,
  History, Images, Import, ListChecks, ListTodo, MessageCircle, PhoneCall, Radio, Video, Wallet,
} from '@lucide/vue'

export const SIDEBAR_KEY = 'ui.sidebar.pinned'
export const sidebarFeatures = [
  { id: 'chat', name: '聊天', icon: MessageCircle, path: '/chat', group: '常用' },
  { id: 'contacts', name: '联系人', icon: BookUser, path: '/contacts', group: '常用' },
  { id: 'sns', name: '朋友圈', icon: Images, path: '/sns', group: '常用' },
  { id: 'favorites', name: '收藏', icon: Bookmark, path: '/favorites', group: '常用' },
  { id: 'agent', name: 'Agent', icon: Bot, path: '/agent', group: '常用' },
  { id: 'files', name: '文件', icon: Files, path: '/search?view=attachments', group: '常用' },
  { id: 'library', name: '本地资料夹', icon: FolderOpen, path: '/library', group: '整理' },
  { id: 'matters', name: '事项', icon: ListChecks, path: '/matters', group: '整理' },
  { id: 'time-machine', name: '聊天时光机', icon: History, path: '/time-machine', group: '回顾' },
  { id: 'wrapped', name: '年度总结', icon: CalendarDays, path: '/wrapped', group: '回顾' },
  { id: 'calls', name: '通话记录', icon: PhoneCall, path: '/calls', group: '微信记录' },
  { id: 'biz', name: '服务号', icon: Radio, path: '/biz', group: '微信记录' },
  { id: 'mini-programs', name: '小程序', icon: AppWindow, path: '/mini-programs', group: '微信记录' },
  { id: 'finder', name: '视频号与直播', icon: Video, path: '/finder', group: '微信记录' },
  { id: 'payments', name: '转账与红包', icon: Wallet, path: '/payments', group: '微信记录' },
  { id: 'import', name: '导入备份', icon: Import, path: '/import', group: '数据管理' },
  { id: 'archive', name: '备份微信账号', icon: Archive, group: '数据管理' },
  { id: 'backup', name: '备份应用资料', icon: Database, group: '数据管理' },
  { id: 'jobs', name: '导出任务', icon: ListTodo, group: '数据管理' },
]

export const defaultPins = sidebarFeatures.slice(0, 6).map(item => item.id)
export const featureById = new Map(sidebarFeatures.map(item => [item.id, item]))

export function readPins() {
  const raw = localStorage.getItem(SIDEBAR_KEY)
  if (raw === null) return [...defaultPins]
  const ids = JSON.parse(raw)
  if (!Array.isArray(ids) || new Set(ids).size !== ids.length || ids.some(id => !featureById.has(id))) {
    throw new Error('常驻栏配置包含重复或未知的功能标识。')
  }
  return ids
}
