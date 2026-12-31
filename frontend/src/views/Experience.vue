<template>
  <div class="page">
    <div class="hero">
      <div>
        <h2 class="hero-title">运维经验案例库</h2>
        <p class="hero-sub">工单验收归档自动生成结构化复盘卡；工程师补充实际根因与维修步骤，审核发布后进入知识库与图谱，AI 诊断可直接引用，并自动回流训练样本池。</p>
      </div>
      <div class="hero-actions">
        <el-button type="primary" :loading="loading" @click="reload">刷新</el-button>
      </div>
    </div>

    <div class="stat-grid">
      <div class="stat-card"><div class="stat-label">经验案例总数</div><div class="stat-value">{{ stats.total || 0 }}<span class="stat-unit">篇</span></div><div class="stat-desc">由已归档工单沉淀</div></div>
      <div class="stat-card"><div class="stat-label">待完善</div><div class="stat-value" style="color:#b0741f">{{ stats.byStatus?.['待完善'] || 0 }}<span class="stat-unit">篇</span></div><div class="stat-desc">等待工程师补充实际根因</div></div>
      <div class="stat-card"><div class="stat-label">待审核</div><div class="stat-value" style="color:#8c1d25">{{ stats.byStatus?.['待审核'] || 0 }}<span class="stat-unit">篇</span></div><div class="stat-desc">等待管理员 / 调度员审核</div></div>
      <div class="stat-card"><div class="stat-label">已发布</div><div class="stat-value" style="color:#2f6b46">{{ stats.byStatus?.['已发布'] || 0 }}<span class="stat-unit">篇</span></div><div class="stat-desc">已入知识库、图谱与样本池</div></div>
      <div class="stat-card"><div class="stat-label">已退回</div><div class="stat-value" style="color:#7a7a7a">{{ stats.byStatus?.['已退回'] || 0 }}<span class="stat-unit">篇</span></div><div class="stat-desc">需修改后重新提交</div></div>
    </div>

    <div class="panel" style="margin-top:16px">
      <div class="panel-head">
        <div>
          <h3 class="panel-title">复盘案例列表</h3>
          <p class="panel-sub">发布后的案例会写入「工单复盘」知识文档并自动向量化，后续 AI 问答可检索到本案例经验。</p>
        </div>
      </div>
      <div class="toolbar">
        <el-select v-model="query.status" placeholder="全部状态" clearable style="width:130px" @change="load(1)">
          <el-option label="待完善" value="待完善" />
          <el-option label="待审核" value="待审核" />
          <el-option label="已发布" value="已发布" />
          <el-option label="已退回" value="已退回" />
        </el-select>
        <el-input v-model="query.keyword" placeholder="搜索案例编号 / 标题 / 设备 / 故障类型" clearable style="width:280px" @keyup.enter="load(1)" />
        <el-button type="primary" @click="load(1)">查询</el-button>
        <el-button @click="resetQuery">重置</el-button>
      </div>
      <el-table :data="rows" v-loading="loading" size="small" border empty-text="暂无经验案例，工单验收归档后会自动生成">
        <el-table-column prop="caseNo" label="案例编号" width="160" />
        <el-table-column prop="title" label="案例标题" min-width="200" show-overflow-tooltip />
        <el-table-column label="设备" min-width="150">
          <template #default="{ row }">
            <div>{{ row.deviceName || '—' }}</div>
            <div class="muted" style="font-size:11.5px">{{ row.deviceNo || '' }} {{ row.deviceLocation ? '· ' + row.deviceLocation : '' }}</div>
          </template>
        </el-table-column>
        <el-table-column prop="faultType" label="故障类型" width="110" />
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="statusType(row.status)" effect="plain">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="满意度" width="80">
          <template #default="{ row }">{{ row.satisfactionScore ? row.satisfactionScore + ' 星' : '—' }}</template>
        </el-table-column>
        <el-table-column prop="updatedAt" label="更新时间" width="150" />
        <el-table-column label="操作" width="255" fixed="right">
          <template #default="{ row }">
            <el-button link type="primary" @click="openDetail(row)">查看</el-button>
            <el-button v-if="canEdit(row)" link type="primary" @click="openEdit(row)">编辑</el-button>
            <el-button v-if="row.status === '待完善' || row.status === '已退回'" link type="warning" @click="doSubmit(row)">提交审核</el-button>
            <el-button v-if="row.status === '待审核' && canReview" link type="success" @click="doApprove(row)">通过并发布</el-button>
            <el-button v-if="row.status === '待审核' && canReview" link type="danger" @click="doReject(row)">退回</el-button>
            <el-button v-if="row.status === '已发布'" link @click="openDetail(row)">已入知识库</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div class="pager">
        <el-pagination background layout="total, prev, pager, next" :total="total" :page-size="query.size" :current-page="query.page" @current-change="load" />
      </div>
    </div>

    <el-dialog v-model="detailVisible" :title="`经验案例 · ${detail.caseNo || ''}`" width="820px">
      <template v-if="detail.id">
        <div class="case-head">
          <div>
            <div class="case-title">{{ detail.title }}</div>
            <div class="muted">{{ detail.deviceName || '—' }}（{{ detail.deviceNo || '—' }}） · {{ detail.deviceLocation || '未设置位置' }} · 故障类型：{{ detail.faultType || '未分类' }}</div>
            <div class="muted">关联工单：{{ detail.orderNo || '—' }} · 创建人：{{ detail.creatorName || '—' }} · 审核人：{{ detail.reviewerName || '—' }}</div>
          </div>
          <div style="text-align:right">
            <el-tag :type="statusType(detail.status)" effect="dark">{{ detail.status }}</el-tag>
            <div v-if="detail.kbDocId" class="muted" style="margin-top:6px">知识文档 #{{ detail.kbDocId }} · 发布 {{ detail.publishedAt || '' }}</div>
          </div>
        </div>
        <div class="case-section"><b>故障现象</b><p>{{ detail.symptom || '未填写' }}</p></div>
        <div class="case-section"><b>AI 诊断结论与依据</b><p class="pre">{{ detail.aiConclusion || '该工单归档时未关联 AI 诊断记录，可由工程师在编辑中补充。' }}</p></div>
        <div class="case-section"><b>实际根因</b><p>{{ detail.rootCause || '待工程师补充' }}</p></div>
        <div class="case-section"><b>排查与维修步骤</b><p class="pre">{{ detail.repairSteps || '待工程师补充' }}</p></div>
        <div class="case-section"><b>备件、工时与验收</b>
          <p>更换备件：{{ detail.partsUsed || '无' }}</p>
          <p>维修工时：{{ detail.repairHours ?? '未记录' }} 小时 · 停机时长：{{ detail.downtimeHours ?? '未记录' }} 小时 · 满意度：{{ detail.satisfactionScore ? detail.satisfactionScore + ' 星' : '未评价' }} {{ detail.satisfactionComment ? '（' + detail.satisfactionComment + '）' : '' }}</p>
        </div>
        <div class="case-section"><b>可复用建议</b><p>{{ detail.reusableAdvice || '未填写' }}</p></div>
        <div v-if="detail.reviewNote" class="case-section"><b>审核记录</b><p>{{ detail.reviewerName || '—' }} · {{ detail.reviewedAt || '—' }}：{{ detail.reviewNote }}</p></div>
      </template>
      <template #footer>
        <el-button @click="detailVisible = false">关闭</el-button>
        <el-button v-if="canEdit(detail)" type="primary" @click="openEdit(detail)">编辑经验卡</el-button>
      </template>
    </el-dialog>

    <el-dialog v-model="editVisible" :title="editForm.id ? '编辑运维经验卡' : '经验卡'" width="860px">
      <el-form label-width="112px" size="small">
        <el-form-item label="案例标题" required><el-input v-model="editForm.title" maxlength="180" /></el-form-item>
        <el-form-item label="故障类型"><el-input v-model="editForm.faultType" maxlength="60" /></el-form-item>
        <el-form-item label="故障现象"><el-input v-model="editForm.symptom" type="textarea" :rows="3" /></el-form-item>
        <el-form-item label="AI 诊断结论"><el-input v-model="editForm.aiConclusion" type="textarea" :rows="4" placeholder="归档时自动快照关联工单的 AI 诊断回答与参考来源，可人工修订" /></el-form-item>
        <el-form-item label="实际根因" required><el-input v-model="editForm.rootCause" type="textarea" :rows="2" placeholder="请填写现场确认的实际根因（提交审核前必填）" /></el-form-item>
        <el-form-item label="排查与维修步骤" required><el-input v-model="editForm.repairSteps" type="textarea" :rows="5" placeholder="按顺序填写排查、处置、更换、验证步骤（提交审核前必填）" /></el-form-item>
        <el-form-item label="更换备件"><el-input v-model="editForm.partsUsed" maxlength="800" placeholder="如：空气滤芯 × 1、温度传感器 × 1" /></el-form-item>
        <el-form-item label="维修工时（h）"><el-input-number v-model="editForm.repairHours" :min="0" :precision="2" :step="0.5" /></el-form-item>
        <el-form-item label="停机时长（h）"><el-input-number v-model="editForm.downtimeHours" :min="0" :precision="2" :step="0.5" /></el-form-item>
        <el-form-item label="可复用建议"><el-input v-model="editForm.reusableAdvice" type="textarea" :rows="3" /></el-form-item>
        <div v-if="editForm.status === '已发布'" class="muted" style="margin-left:112px">该案例已发布，保存后会同步更新知识库文档、图谱三元组与训练样本。</div>
      </el-form>
      <template #footer>
        <el-button @click="editVisible = false">取消</el-button>
        <el-button v-if="editForm.status !== '已发布'" :loading="saving" @click="saveEdit(false)">保存</el-button>
        <el-button v-if="editForm.status === '待完善' || editForm.status === '已退回'" type="primary" :loading="saving" @click="saveEdit(true)">保存并提交审核</el-button>
        <el-button v-if="editForm.status === '已发布'" type="primary" :loading="saving" @click="saveEdit(false)">保存并同步知识库</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref } from 'vue'
import { useRoute } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../stores/user'
import {
  getOpsCases, getOpsCaseStats, getOpsCase, updateOpsCase, submitOpsCase, reviewOpsCase
} from '../api'

const route = useRoute()
const store = useUserStore()
const canReview = computed(() => store.hasRole('ADMIN', 'DISPATCHER'))

const loading = ref(false)
const rows = ref([])
const total = ref(0)
const stats = ref({ total: 0, byStatus: {} })
const query = reactive({ status: '', keyword: '', page: 1, size: 10 })

const detailVisible = ref(false)
const detail = ref({})
const editVisible = ref(false)
const saving = ref(false)
const editForm = reactive({
  id: null, status: '', title: '', faultType: '', symptom: '', aiConclusion: '', rootCause: '',
  repairSteps: '', partsUsed: '', repairHours: null, downtimeHours: null, reusableAdvice: ''
})

function statusType(s) {
  if (s === '已发布') return 'success'
  if (s === '待审核') return 'warning'
  if (s === '已退回') return 'danger'
  return 'info'
}

function canEdit(row) {
  if (!row) return false
  if ((row.status === '待完善' || row.status === '已退回') && store.hasRole('ADMIN', 'DISPATCHER', 'ENGINEER')) return true
  if ((row.status === '待审核' || row.status === '已发布') && canReview.value) return true
  return false
}

async function load(p) {
  if (p) query.page = p
  loading.value = true
  try {
    const params = { page: query.page, size: query.size }
    if (query.status) params.status = query.status
    if (query.keyword.trim()) params.keyword = query.keyword.trim()
    const [data, st] = await Promise.all([getOpsCases(params), getOpsCaseStats()])
    rows.value = data.records || []
    total.value = data.total || 0
    stats.value = st || { total: 0, byStatus: {} }
  } finally {
    loading.value = false
  }
}

function resetQuery() {
  query.status = ''
  query.keyword = ''
  load(1)
}

async function reload() {
  await load(query.page)
  if (detailVisible.value && detail.value.id) {
    try { detail.value = await getOpsCase(detail.value.id) } catch (e) { /* ignore */ }
  }
}

async function openDetail(row) {
  try {
    detail.value = await getOpsCase(row.id)
    detailVisible.value = true
  } catch (e) { /* ignore */ }
}

function openEdit(row) {
  Object.assign(editForm, {
    id: row.id,
    status: row.status,
    title: row.title || '',
    faultType: row.faultType || '',
    symptom: row.symptom || '',
    aiConclusion: row.aiConclusion || '',
    rootCause: row.rootCause || '',
    repairSteps: row.repairSteps || '',
    partsUsed: row.partsUsed || '',
    repairHours: row.repairHours == null ? null : Number(row.repairHours),
    downtimeHours: row.downtimeHours == null ? null : Number(row.downtimeHours),
    reusableAdvice: row.reusableAdvice || ''
  })
  detailVisible.value = false
  editVisible.value = true
}

async function saveEdit(andSubmit) {
  if (!editForm.title.trim()) { ElMessage.warning('请填写案例标题'); return }
  if (andSubmit && !editForm.rootCause.trim()) { ElMessage.warning('提交审核前请补充实际根因'); return }
  if (andSubmit && !editForm.repairSteps.trim()) { ElMessage.warning('提交审核前请补充排查与维修步骤'); return }
  saving.value = true
  try {
    const payload = {
      title: editForm.title, faultType: editForm.faultType, symptom: editForm.symptom,
      aiConclusion: editForm.aiConclusion, rootCause: editForm.rootCause, repairSteps: editForm.repairSteps,
      partsUsed: editForm.partsUsed, repairHours: editForm.repairHours, downtimeHours: editForm.downtimeHours,
      reusableAdvice: editForm.reusableAdvice
    }
    await updateOpsCase(editForm.id, payload)
    if (andSubmit) {
      await submitOpsCase(editForm.id)
      ElMessage.success('已提交审核，等待管理员或调度员发布')
    } else if (editForm.status === '已发布') {
      ElMessage.success('已保存并同步知识库、图谱与训练样本')
    } else {
      ElMessage.success('经验卡已保存')
    }
    editVisible.value = false
    await reload()
  } finally {
    saving.value = false
  }
}

async function doSubmit(row) {
  try {
    await ElMessageBox.confirm('提交后案例进入待审核，由管理员或调度员审核发布到知识库与图谱。确认提交？', `提交审核 · ${row.caseNo}`, { type: 'warning' })
  } catch (e) { return }
  await submitOpsCase(row.id)
  ElMessage.success('已提交审核')
  await reload()
}

async function doApprove(row) {
  try {
    await ElMessageBox.confirm('审核通过后将：写入知识库并自动切片向量化、写入图谱三元组、生成 SFT 训练样本并自动采纳。确认发布？', `通过并发布 · ${row.caseNo}`, { confirmButtonText: '确认发布', type: 'warning' })
  } catch (e) { return }
  await reviewOpsCase(row.id, { approved: true, note: '审核通过，发布到知识库与图谱' })
  ElMessage.success('经验案例已发布，AI 问答可检索引用，并已进入训练样本池')
  await reload()
}

async function doReject(row) {
  let note = ''
  try {
    const res = await ElMessageBox.prompt('请填写退回原因（可留空使用默认提示）：', `退回案例 · ${row.caseNo}`, { confirmButtonText: '确认退回', cancelButtonText: '取消', inputValue: '' })
    note = res.value || ''
  } catch (e) { return }
  await reviewOpsCase(row.id, { approved: false, note })
  ElMessage.success('已退回，工程师可修改后重新提交')
  await reload()
}

onMounted(async () => {
  await load(1)
  const caseId = route.query.caseId
  if (caseId) {
    try {
      detail.value = await getOpsCase(caseId)
      detailVisible.value = true
    } catch (e) { /* ignore */ }
  }
})
</script>

<style scoped>
.hero {
  display: flex; justify-content: space-between; align-items: center; gap: 16px; flex-wrap: wrap;
  background: linear-gradient(110deg, #5b141b 0%, #8c1d25 55%, #a9792f 130%);
  color: #fff; border-radius: 14px; padding: 22px 26px;
  box-shadow: 0 8px 24px rgba(91, 20, 27, 0.25);
}
.hero-title { margin: 0; font-size: 21px; letter-spacing: 1px; }
.hero-sub { margin: 8px 0 0; font-size: 13px; color: #f1e0cf; max-width: 900px; line-height: 1.7; }
.hero-actions { display: flex; gap: 10px; }
.hero-actions .el-button--primary { background: #fff; color: #8c1d25; border-color: #fff; }
.hero-actions .el-button--primary:hover { background: #f7ead9; border-color: #f7ead9; color: #8c1d25; }
.stat-grid { display: grid; grid-template-columns: repeat(5, minmax(0, 1fr)); gap: 14px; margin-top: 16px; }
.stat-card { background: #fff; border-radius: 12px; padding: 16px 18px; border: 1px solid rgba(218, 207, 195, 0.6); box-shadow: 0 2px 10px rgba(60, 40, 20, 0.05); }
.stat-label { font-size: 12.5px; color: var(--cup-muted); }
.stat-value { font-size: 28px; font-weight: 800; margin: 6px 0 4px; line-height: 1.1; }
.stat-unit { font-size: 13px; font-weight: 500; margin-left: 4px; color: var(--cup-muted); }
.stat-desc { font-size: 11.5px; color: #94887c; line-height: 1.5; }
@media (max-width: 1100px) { .stat-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); } }
.case-head { display: flex; justify-content: space-between; gap: 16px; padding-bottom: 12px; border-bottom: 1px solid #eee3d5; margin-bottom: 12px; }
.case-title { font-size: 17px; font-weight: 700; color: #3d342c; margin-bottom: 6px; }
.case-section { margin-bottom: 12px; font-size: 13px; color: #3d342c; line-height: 1.75; }
.case-section b { display: block; color: #8c1d25; margin-bottom: 3px; }
.case-section p { margin: 2px 0; white-space: pre-wrap; }
.case-section p.pre { white-space: pre-wrap; }
.muted { color: #94887c; font-size: 12px; }
</style>
