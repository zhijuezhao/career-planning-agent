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
  return get<{ total: number; items: AutomationSchedule[] }>('/admin/automation/schedules')
}

export function createAutomationSchedule(data: {
  source_key: string
  source_name: string
  source_type: string
  industry?: string
  keywords: string
  interval_days: number
}) {
  return post<AutomationSchedule>('/admin/automation/schedules', data)
}

export function updateAutomationSchedule(id: number, data: Partial<AutomationSchedule>) {
  return patch<AutomationSchedule>(`/admin/automation/schedules/${id}`, data)
}

export function runAutomationSchedule(id: number) {
  return post<{ task_id: number; status: string }>(`/admin/automation/schedules/${id}/run`)
}

export function archiveAutomationSchedule(id: number) {
  return del(`/admin/automation/schedules/${id}`)
}
