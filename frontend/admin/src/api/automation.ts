import { del, get, patch, post } from './request'

export interface AutomationSchedule {
  id: number
  source_key: string
  source_name: string
  source_type: string
  industry?: string | null
  keywords?: string | null
  interval_days: number
  is_active: boolean
  last_run_at?: string | null
  last_item_count?: number | null
  created_at: string
}

export function listAutomationSchedules() {
  return get<{ total: number; items: AutomationSchedule[] }>('/v1/admin/automation/schedules')
}

export function createAutomationSchedule(data: {
  source_key: string
  source_name: string
  source_type: string
  industry?: string
  keywords: string
  interval_days: number
}) {
  return post<AutomationSchedule>('/v1/admin/automation/schedules', data)
}

export function updateAutomationSchedule(id: number, data: Partial<AutomationSchedule>) {
  return patch<AutomationSchedule>(`/v1/admin/automation/schedules/${id}`, data)
}

export function runAutomationSchedule(id: number) {
  return post<{ task_id: number; status: string }>(`/v1/admin/automation/schedules/${id}/run`)
}

export function archiveAutomationSchedule(id: number) {
  return del(`/v1/admin/automation/schedules/${id}`)
}

export interface AutomationSource {
  name: string
  label: string
  requires_browser: boolean
  requires_login: boolean
}

/** 后端登记的采集源（避免前端自己抄一份；填错源后端会 400 并列出可用源） */
export function listAutomationSources() {
  return get<{ sources: AutomationSource[] }>('/v1/admin/automation/sources')
}
