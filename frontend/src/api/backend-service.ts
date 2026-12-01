import { request } from './client'
import { moduleMeta } from '@/data/modules'
import type { ActionResult, EntryRow, OverviewResult, PageResult } from '@/data/types'

export { moduleMeta }

export async function listEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<PageResult> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}?${query}`)
  if (!response.ok) throw new Error('业务数据读取失败')
  return await response.json()
}

export async function createEntry(
  key: string,
  values: Record<string, string>,
): Promise<ActionResult> {
  const response = await request(`/api/${key}`, {
    method: 'POST',
    body: JSON.stringify({ values }),
  })
  return await response.json()
}

export async function runAction(
  key: string,
  id: number,
  action: string,
  options: { shift?: string; receiptId?: number } = {},
): Promise<ActionResult> {
  const response = await request(`/api/${key}/${id}/actions`, {
    method: 'POST',
    body: JSON.stringify({
      action,
      ...(options.shift ? { shift: options.shift } : {}),
      ...(options.receiptId ? { receipt_id: options.receiptId } : {}),
    }),
  })
  return await response.json()
}

export async function downloadEntries(
  key: string,
  filters: Record<string, string> = {},
): Promise<void> {
  const query = new URLSearchParams(filters).toString()
  const response = await request(`/api/${key}/export?${query}`)
  if (!response.ok) throw new Error('业务数据导出失败')
  const url = URL.createObjectURL(await response.blob())
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = `${key}.csv`
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}

export async function loadOverview(): Promise<OverviewResult> {
  const response = await request('/api/overview')
  if (!response.ok) throw new Error('运营概览读取失败')
  return await response.json()
}

// --- 跨模块联动 API ---

// --- 防火风险巡查 API ---

export type RiskRecord = {
  id: number
  记录站点: string
  巡查区域: string | null
  记录时段: string | null
  来源类型: string | null
  实测风速: number | null
  降水量: number | null
  已确认: boolean
  判定: string
  判定说明: string
  缺失项: string[]
  有效: boolean
  更正原记录id: number | null
  更正为记录id: number | null
  办理状态: string
  凭据编号: string | null
  接手班组: string | null
  更正时接手班组: string | null
}

export type RiskReceipt = {
  id: number
  凭据编号: string
  区域: string
  记录时段: string
  记录id: number
  来源类型: string
  采用风速: number
  采用降水量: number
  风速阈值: number
  降水阈值: number
  判定: string
  完整: boolean
  缺失项: string[]
  办理班组: string
  关联防火记录id: number | null
  状态: string
}

export type RiskOverview = {
  policy: { 风速阈值: number; 降水阈值: number; 规则: string; 变更人员: string; 变更时间: string }
  records: RiskRecord[]
  alerts: Record<string, any>[]
  receipts: RiskReceipt[]
}

export async function loadRiskOverview(): Promise<{ ok: boolean } & RiskOverview> {
  const response = await request('/api/risk-patrol')
  if (!response.ok) throw new Error('风险巡查数据读取失败')
  return await response.json()
}

export async function updateRiskPolicy(
  windThreshold: number,
  rainThreshold: number,
  changedBy = '管理局防火办',
): Promise<{ ok: boolean; message: string; recomputed_alerts: number }> {
  const response = await request('/api/risk-patrol/policy', {
    method: 'POST',
    body: JSON.stringify({
      wind_threshold: windThreshold,
      rain_threshold: rainThreshold,
      changed_by: changedBy,
    }),
  })
  return await response.json()
}

export async function releaseRiskReceipt(receiptId: number, shift?: string): Promise<string> {
  const response = await request(`/api/risk-patrol/receipts/${receiptId}/release`, {
    method: 'POST',
    body: JSON.stringify({ shift }),
  })
  const body = await response.json()
  if (!body.ok) throw new Error(body.message ?? '解除风险失败')
  return body.message
}

export async function traceRiskRecord(recordId: number): Promise<any> {
  const response = await request(`/api/risk-patrol/records/${recordId}/trace`)
  if (!response.ok) throw new Error('气象记录回查失败')
  return await response.json()
}

export async function loadCrossDashboard(): Promise<any> {  const response = await request('/api/cross/dashboard')
  if (!response.ok) throw new Error('跨模块看板读取失败')
  return await response.json()
}

export async function loadRouteObservations(routeId: number): Promise<any> {
  const response = await request(`/api/cross/route/${routeId}/observations`)
  if (!response.ok) throw new Error('路线关联观测加载失败')
  return await response.json()
}

export async function loadRouteIllegalClues(routeId: number): Promise<any> {
  const response = await request(`/api/cross/route/${routeId}/illegal-clues`)
  if (!response.ok) throw new Error('路线关联线索加载失败')
  return await response.json()
}

export async function loadReportSummary(reportId: number): Promise<any> {
  const response = await request(`/api/cross/report/${reportId}/summary`)
  if (!response.ok) throw new Error('报告汇总加载失败')
  return await response.json()
}
