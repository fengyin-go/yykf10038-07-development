<template>
  <section class="page risk-board">
    <header class="page-head">
      <div>
        <h2>防火风险巡查</h2>
        <p class="page-desc">
          站点气象记录按巡查区域判定风险：{{ policy.规则 }}。未确认、缺读数或只有风力级别的记录标为待核。
        </p>
      </div>
      <div class="page-actions">
        <button class="btn" data-testid="risk-refresh" type="button" @click="reload">刷新</button>
      </div>
    </header>

    <div v-if="loading" class="loading">加载中…</div>
    <div v-else-if="errorMessage" class="error-text">{{ errorMessage }}</div>

    <template v-else>
      <div class="stat-row">
        <article class="stat-card">
          <span class="stat-label">升级依据 / 待核</span>
          <strong class="stat-value">{{ escalateCount }} / {{ pendingCount }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">已接手巡查</span>
          <strong class="stat-value">{{ activeCount }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">已解除风险</span>
          <strong class="stat-value">{{ releasedCount }}</strong>
        </article>
      </div>

      <form class="analysis-form" @submit.prevent="applyPolicy">
        <label>
          <span>风速阈值（m/s）</span>
          <input v-model.number="windThreshold" data-testid="policy-wind" type="number" step="0.1" min="0.1" />
        </label>
        <label>
          <span>降水阈值（mm）</span>
          <input v-model.number="rainThreshold" data-testid="policy-rain" type="number" step="0.1" min="0" />
        </label>
        <button class="btn" data-testid="policy-apply" type="submit">按新标准重算未办理告警</button>
        <span class="page-desc">已接手的凭据保留当时采用的读数和阈值。</span>
      </form>

      <section class="cross-section">
        <h3>站点气象来报判定</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>记录</th>
              <th>站点 / 区域</th>
              <th>时段</th>
              <th>来报类型</th>
              <th>实测风速</th>
              <th>近一小时降水</th>
              <th>判定</th>
              <th>办理状态</th>
              <th>凭据</th>
              <th>更正时接手班组</th>
              <th>回查</th>
            </tr>
          </thead>
          <tbody>
            <tr
              v-for="row in areaRecords"
              :key="row.id"
              :data-testid="`risk-record-${row.id}`"
              :data-verdict="row.判定"
            >
              <td>{{ row.id }}</td>
              <td>{{ row.记录站点 }}<br /><span class="page-desc">{{ row.巡查区域 ?? '—' }}</span></td>
              <td>{{ row.记录时段 ?? '—' }}</td>
              <td>{{ row.来源类型 ?? '—' }}</td>
              <td>{{ row.实测风速 ?? '—' }}</td>
              <td>{{ row.降水量 ?? '—' }}</td>
              <td>
                <strong>{{ row.判定 }}</strong>
                <div class="page-desc">{{ row.判定说明 }}</div>
                <div v-if="!row.有效 && row.更正为记录id" class="page-desc">
                  已被记录 {{ row.更正为记录id }} 替代
                </div>
              </td>
              <td>{{ row.办理状态 }}</td>
              <td>{{ row.凭据编号 ?? '—' }}</td>
              <td>{{ row.更正时接手班组 ?? '—' }}</td>
              <td>
                <button class="link" type="button" :data-testid="`risk-trace-${row.id}`" @click="trace(row)">
                  回查
                </button>
              </td>
            </tr>
            <tr v-if="!areaRecords.length">
              <td colspan="11" class="empty-state">北坡暂无站点气象来报</td>
            </tr>
          </tbody>
        </table>
      </section>

      <section class="cross-section">
        <h3>风险巡查凭据</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>凭据编号</th>
              <th>区域</th>
              <th>采用时段</th>
              <th>采用风速</th>
              <th>采用降水</th>
              <th>判定阈值</th>
              <th>办理班组</th>
              <th>状态</th>
              <th>关联防火记录</th>
              <th>解除</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in receipts" :key="item.id" :data-testid="`risk-receipt-${item.id}`">
              <td>{{ item.凭据编号 }}</td>
              <td>{{ item.区域 }}</td>
              <td>{{ item.记录时段 }}</td>
              <td>{{ item.采用风速 }}</td>
              <td>{{ item.采用降水量 }}</td>
              <td>{{ item.风速阈值 }}m/s / {{ item.降水阈值 }}mm</td>
              <td>{{ item.办理班组 }}</td>
              <td>{{ item.状态 }}</td>
              <td>{{ item.关联防火记录id ?? '—' }}</td>
              <td>
                <button
                  v-if="item.状态 === '已接手'"
                  class="link"
                  type="button"
                  :data-testid="`risk-release-${item.id}`"
                  @click="release(item)"
                >
                  按原凭据解除
                </button>
              </td>
            </tr>
            <tr v-if="!receipts.length">
              <td colspan="10" class="empty-state">暂无风险巡查凭据</td>
            </tr>
          </tbody>
        </table>
        <p v-if="lastMessage" class="page-desc" data-testid="risk-message">{{ lastMessage }}</p>
      </section>

      <div v-if="traceResult" class="analysis-form" data-testid="risk-trace-result">
        <h3>回查记录 {{ traceResult.record.id }}</h3>
        <dl class="dag-detail">
          <dt>实际采用的时段</dt>
          <dd>{{ traceResult.采用的时段 ?? '尚未接手巡查' }}</dd>
          <dt>实际采用的读数</dt>
          <dd>
            风速 {{ traceResult.采用的读数.风速 || '—' }}m/s，
            降水 {{ traceResult.采用的读数.降水量 || '—' }}mm
          </dd>
          <dt>更正发生时已接手的班组</dt>
          <dd>{{ traceResult.更正时接手班组 ?? '—' }}</dd>
          <dt>来报类型 / 判定</dt>
          <dd>
            {{ traceResult.record.来源类型 ?? '—' }} / {{ traceResult.alert?.判定 ?? '—' }}
          </dd>
        </dl>
        <button class="btn ghost" type="button" @click="traceResult = null">关闭回查</button>
      </div>
    </template>
  </section>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'

import { loadRiskOverview, releaseRiskReceipt, traceRiskRecord, updateRiskPolicy } from '@/api/backend-service'
import type { RiskOverview, RiskReceipt, RiskRecord } from '@/api/backend-service'

const overview = ref<RiskOverview | null>(null)
const loading = ref(true)
const errorMessage = ref('')
const lastMessage = ref('')
const traceResult = ref<any>(null)
const windThreshold = ref(12)
const rainThreshold = ref(2)

const policy = computed(() => overview.value?.policy ?? { 规则: '', 风速阈值: 12, 降水阈值: 2 })
const records = computed<RiskRecord[]>(() => overview.value?.records ?? [])
const receipts = computed<RiskReceipt[]>(() => overview.value?.receipts ?? [])
const areaRecords = computed(() =>
  records.value.filter((row) => row.巡查区域 && row.巡查区域.includes('北坡')),
)
const escalateCount = computed(() => areaRecords.value.filter((row) => row.判定 === '升级依据').length)
const pendingCount = computed(() => areaRecords.value.filter((row) => row.判定 === '待核').length)
const activeCount = computed(() => receipts.value.filter((item) => item.状态 === '已接手').length)
const releasedCount = computed(() => receipts.value.filter((item) => item.状态 === '已解除').length)

async function reload() {
  errorMessage.value = ''
  try {
    const result = await loadRiskOverview()
    overview.value = result
    windThreshold.value = result.policy.风速阈值
    rainThreshold.value = result.policy.降水阈值
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '风险巡查数据读取失败'
  } finally {
    loading.value = false
  }
}

async function applyPolicy() {
  errorMessage.value = ''
  try {
    const result = await updateRiskPolicy(windThreshold.value, rainThreshold.value)
    if (!result.ok) throw new Error(result.message)
    lastMessage.value = `${result.message}（重算 ${result.recomputed_alerts} 条）`
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '阈值变更失败'
  }
}async function trace(row: RiskRecord) {
  errorMessage.value = ''
  try {
    traceResult.value = await traceRiskRecord(row.id)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '回查失败'
  }
}

async function release(item: RiskReceipt) {
  errorMessage.value = ''
  try {
    const message = await releaseRiskReceipt(item.id)
    lastMessage.value = message
    await reload()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '解除风险失败'
  }
}

onMounted(reload)
</script>
