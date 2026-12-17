// 只注册业务里实际用到的 Element Plus 图标，避免把整套 300+ 图标打进首屏 bundle。
// 新增图标时：优先在组件内按需 import；如果模板里直接用 <Refresh /> 或动态 :is="'Refresh'"，
// 把图标名补进下面这个列表即可。
import {
  ArrowDown, Briefcase, ChatDotRound, Connection,
  Cpu, Document, DocumentChecked, ElementPlus,
  Expand, Files, Fold, Folder,
  FolderOpened, Key, Loading, Lock,
  Odometer, OfficeBuilding, PieChart, Setting,
  Top, Upload, User,
} from '@element-plus/icons-vue'

export const globalIcons = {
  ArrowDown, Briefcase, ChatDotRound, Connection,
  Cpu, Document, DocumentChecked, ElementPlus,
  Expand, Files, Fold, Folder,
  FolderOpened, Key, Loading, Lock,
  Odometer, OfficeBuilding, PieChart, Setting,
  Top, Upload, User,
}
