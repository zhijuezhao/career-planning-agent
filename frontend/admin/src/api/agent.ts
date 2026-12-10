import { get, post } from './request'

export interface AgentTaskStep {
  id: number
  step_key: string
  step_name: string
  attempt: number
  status: string
  stats?: Record<string, unknown> | null
  message?: string | null
  error?: string | null
  started_at: string
  finished_at?: string | null
}

export interface AgentTask {
  id: number
  task_key: string
  task_type: string
  trigger: string
  industry_code?: string | null
  adapter?: string | null
  input: Record<string, unknown>
  status: string
  progress: number
  stats?: Record<string, unknown> | null
  summary_text?: string | null
  summary_json?: Record<string, unknown> | null
  error?: string | null
  created_by?: number | null
  started_at?: string | null
  finished_at?: string | null
  created_at: string
  steps?: AgentTaskStep[]
}

export interface AgentTaskList {
  total: number
  items: AgentTask[]
}

export interface WorkflowStepSpec {
  key: string
  title: string
  detail: string
  on_failure: string
}

export interface WorkflowSpec {
  task_type: string
  title: string
  purpose: string
  steps: WorkflowStepSpec[]
}

export type BoardNodeStatus =
  | 'pending'
  | 'running'
  | 'completed'
  | 'failed'
  | 'blocked'
  | 'skipped'

export interface BoardNode {
  key: string
  title: string
  detail: string
  on_failure: string
  status: BoardNodeStatus
  message?: string | null
  error?: string | null
  attempt: number
  stats?: Record<string, unknown> | null
  started_at?: string | null
  finished_at?: string | null
}

export interface TaskBoard {
  task: Pick<
    AgentTask,
    'id' | 'task_key' | 'task_type' | 'adapter' | 'status' | 'progress' | 'error' | 'summary_text'
  > & { started_at?: string | null; finished_at?: string | null }
  workflow: WorkflowSpec | null
  nodes: BoardNode[]
  counts: Record<string, number>
  terminal: boolean
  failed_node: string | null
  current_node: string | null
}


export function listAgentTasks(params?: {
  skip?: number
  limit?: number
  status?: string
  task_type?: string
}) {
  return get<AgentTaskList>('/v1/admin/agent/tasks', { params })
}

export function getAgentTask(id: number) {
  return get<AgentTask>(`/v1/admin/agent/tasks/${id}`)
}

export function createAgentTask(data: {
  task_type: string
  task_key?: string
  industry_code?: string
  adapter?: string
  input?: Record<string, unknown>
}) {
  return post<AgentTask>('/v1/admin/agent/tasks', data)
}

export function startAgentTask(id: number) {
  return post<AgentTask>(`/v1/admin/agent/tasks/${id}/start`)
}

export function retryAgentTask(id: number) {
  return post<AgentTask>(`/v1/admin/agent/tasks/${id}/retry`)
}

export function cancelAgentTask(id: number) {
  return post<AgentTask>(`/v1/admin/agent/tasks/${id}/cancel`)
}

export function listWorkflows() {
  return get<{ workflows: WorkflowSpec[] }>('/v1/admin/agent/tasks/workflows')
}

export function getTaskBoard(id: number) {
  return get<TaskBoard>(`/v1/admin/agent/tasks/${id}/board`, { timeout: 15000 })
}
