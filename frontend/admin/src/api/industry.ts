import { del, get, patch, post } from './request'

export interface Industry {
  code: string
  name: string
  aliases: string[]
  level: number
  parent_code?: string | null
  is_active: boolean
  created_at: string
  updated_at: string
}

export interface JobFamily {
  id: number
  industry_code: string
  title: string
  title_key: string
  aliases: string[]
  source: string
  status: string
  sample_target: number
  priority: number
  is_active: boolean
  notes?: string | null
  created_at: string
  updated_at: string
}

export function listIndustries(includeInactive = false) {
  return get<{ total: number; items: Industry[] }>('/admin/collect/industries', {
    params: { include_inactive: includeInactive },
  })
}

export function createIndustry(data: { code: string; name: string; aliases?: string[] }) {
  return post<Industry>('/admin/collect/industries', data)
}

export function updateIndustry(code: string, data: Partial<Industry>) {
  return patch<Industry>(`/admin/collect/industries/${code}`, data)
}

export function deleteIndustry(code: string) {
  return del(`/admin/collect/industries/${code}`)
}

export function listFamilies(params?: { industry_code?: string; status?: string }) {
  return get<{ total: number; items: JobFamily[] }>('/admin/collect/families', { params })
}

export function createFamily(data: {
  industry_code: string
  title: string
  aliases?: string[]
  sample_target?: number
}) {
  return post<JobFamily>('/admin/collect/families', data)
}

export function updateFamily(id: number, data: Partial<JobFamily>) {
  return patch<JobFamily>(`/admin/collect/families/${id}`, data)
}

export function deleteFamily(id: number) {
  return del(`/admin/collect/families/${id}`)
}

export function generateFamilies(industry_code: string, limit = 10) {
  return post<{ total: number; items: JobFamily[] }>('/admin/collect/families/generate', {
    industry_code,
    limit,
  })
}

export function bulkApproveFamilies(family_ids: number[]) {
  return post<{ total: number; items: JobFamily[] }>('/admin/collect/families/bulk-approve', {
    family_ids,
  })
}
