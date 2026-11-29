import { request } from './client'

/** 补训接续：报名回执、课次、班组确认与办结。 */
export type RetrainRequestView = {
  id: number
  补训接续号: string
  班组: string
  报名人: string
  报名时间: string
  状态: string
  申请人数: number
  实际受理人数: number
  归属: '已有课次' | '尚未安排'
  has_session: boolean
  session: Record<string, unknown> | null
  课次: Record<string, unknown> | null
  演练待办: Record<string, unknown> | null
  回执: Record<string, unknown>
  依据快照: Record<string, unknown>
  办理状态: string
  已完训: boolean
  仍有补训义务: boolean
  演练已归档?: boolean
  操作记录: { 时间: string; 操作: string; 操作人: string; 说明: string }[]
}

export type DrillRetrainView = {
  ok: boolean
  drill_id: number
  suggestion: { needs_training: boolean; reason: string }
  补训建议: string
  报名: RetrainRequestView[]
  课次: Record<string, unknown>[]
  演练待办: Record<string, unknown>[]
  有效补训数: number
  可接续办理: boolean
  归属: Record<string, string>
}

export type RetrainResult = {
  ok: boolean
  message: string
  duplicate?: boolean
  补训接续号?: string
  班组?: string
  实际受理人数?: number
  办理状态?: string
  归属?: string
  has_session?: boolean
  回执?: Record<string, unknown>
  课次?: Record<string, unknown> | null
  演练待办?: Record<string, unknown> | null
  依据快照?: Record<string, unknown>
  报名?: RetrainRequestView
  training_record?: Record<string, unknown>
  [key: string]: unknown
}

async function postJson<T>(path: string, body: Record<string, unknown>): Promise<T> {
  const response = await request(path, {
    method: 'POST',
    body: JSON.stringify(body),
  })
  if (!response.ok) throw new Error(`接口返回 ${response.status}，补训办理未保存`)
  return (await response.json()) as T
}

const MEMORY_KEY = 'retrain:last-continuity'

/** 上一次办理的接续号：报名返回回执前中断时，重开页面仍能接上原报名。 */
export function rememberContinuityNo(continuityNo: string): void {
  try {
    window.sessionStorage.setItem(MEMORY_KEY, continuityNo)
  } catch {
    /* 隐私模式下 sessionStorage 不可用，忽略即可 */
  }
}

export function lastContinuityNo(): string {
  try {
    return window.sessionStorage.getItem(MEMORY_KEY) ?? ''
  } catch {
    return ''
  }
}

export async function loadDrillRetrain(drillId: number): Promise<DrillRetrainView> {
  const response = await request(`/api/retrain/drill/${drillId}`)
  if (!response.ok) throw new Error('补训接续读取失败')
  return (await response.json()) as DrillRetrainView
}

export async function loadRetrain(continuityNo: string): Promise<RetrainResult & RetrainRequestView> {
  const response = await request(`/api/retrain/${encodeURIComponent(continuityNo)}`)
  if (!response.ok) throw new Error('补训接续读取失败')
  return (await response.json()) as RetrainResult & RetrainRequestView
}

export async function loadObligations(): Promise<{
  total: number
  items: RetrainRequestView[]
  message: string
}> {
  const response = await request('/api/retrain/obligations')
  if (!response.ok) throw new Error('补训义务读取失败')
  return await response.json()
}

export function enrollRetrain(body: Record<string, unknown>): Promise<RetrainResult> {
  return postJson<RetrainResult>('/api/retrain/enroll', body)
}

export function arrangeRetrain(continuityNo: string, body: Record<string, unknown>): Promise<RetrainResult> {
  return postJson<RetrainResult>(`/api/retrain/${encodeURIComponent(continuityNo)}/arrange`, body)
}

export function confirmRetrain(continuityNo: string, body: Record<string, unknown>): Promise<RetrainResult> {
  return postJson<RetrainResult>(`/api/retrain/${encodeURIComponent(continuityNo)}/confirm`, body)
}

export function completeRetrain(continuityNo: string, body: Record<string, unknown>): Promise<RetrainResult> {
  return postJson<RetrainResult>(`/api/retrain/${encodeURIComponent(continuityNo)}/complete`, body)
}
