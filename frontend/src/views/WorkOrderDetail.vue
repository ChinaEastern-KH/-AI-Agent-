<template>
  <div class="page" v-loading="loading">
    <div class="panel head-panel">
      <div class="head-row">
        <div>
          <el-button link type="primary" @click="$router.push('/work-orders')">← 返回工单列表</el-button>
          <h2 class="wo-title">
            {{ order.title }}
            <el-tag :type="STATUS_TAG_TYPE[order.status] || 'info'" style="margin-left: 10px">{{ STATUS_LABELS[order.status] || order.status }}</el-tag>
            <el-tag :type="URGENCY_TAG_TYPE[order.urgency] || 'info'" effect="plain" style="margin-left: 6px">紧急度 {{ order.urgency }}</el-tag>
          </h2>
          <div class="muted">工单号 <span class="mono">{{ order.orderNo }}</span> · 上报于 {{ order.createdAt }}</div>
        </div>
        <div class="head-actions">
          <el-button @click="aiAssist" :loading="aiLoading">AI 诊断建议</el-button>
          <el-button v-if="canAssign" type="primary" @click="openAssign">智能派单 / 派单</el-button>
          <el-button v-if="canRate" type="warning" plain @click="openRate">满意度评价</el-button>
          <el-button v-if="canAccept" type="primary" @click="doAccept">接单</el-button>
          <el-button v-if="canComplete" type="primary" @click="openComplete">完成维修</el-button>
          <el-button v-if="canArchive" type="success" @click="doArchive">验收归档</el-button>
          <el-button v-if="canCancel" type="danger" plain @click="openCancel">取消工单</el-button>
        </div>
      </div>

      <el-alert v-if="order.status === '已取消'" type="error" :closable="false" style="margin-top: 12px"
        :title="`工单已取消${order.cancelReason ? '：' + order.cancelReason : ''}`" />
      <el-steps v-else :active="stepActive" align-center finish-status="success" style="margin-top: 18px">
        <el-step title="待派单" :description="order.createdAt || ''" />
        <el-step title="待接单" :description="order.assignedAt || ''" />
        <el-step title="维修中" :description="order.acceptedAt || ''" />
        <el-step title="待验收" :description="order.completedAt || ''" />
        <el-step title="已归档" :description="order.archivedAt || ''" />
      </el-steps>
    </div>

    <div class="grid-main">
      <div class="panel">
        <h3 class="panel-title">故障信息</h3>
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item label="故障设备">
            <el-link type="primary" @click="$router.push('/devices')">{{ order.deviceName }}（{{ order.deviceNo }}）</el-link>
          </el-descriptions-item>
          <el-descriptions-item label="设备位置">{{ order.deviceLocation }}</el-descriptions-item>
          <el-descriptions-item label="故障类型">{{ order.faultType || '-' }}</el-descriptions-item>
          <el-descriptions-item label="上报人">{{ order.reporterName }}</el-descriptions-item>
          <el-descriptions-item label="负责人">{{ order.assigneeName || '未指派' }}</el-descriptions-item>
          <el-descriptions-item label="工单来源">
            <el-tag v-if="order.sourceType && order.sourceType !== '报修'" size="small" type="danger" effect="plain">{{ order.sourceLabel || order.sourceType }}</el-tag>
            <span v-else>现场报修</span>
          </el-descriptions-item>
          <el-descriptions-item label="SLA 状态">
            <el-tag v-if="order.slaStatus" size="small" :type="order.slaStatus.includes('超时') ? 'danger' : order.slaStatus === '即将超时' ? 'warning' : order.slaStatus === '已完成' ? 'success' : 'info'" effect="plain">
              {{ order.slaStatus }}{{ order.slaOverdueMinutes > 0 ? `（超时 ${order.slaOverdueMinutes} 分钟）` : '' }}
            </el-tag>
            <span class="muted" style="margin-left: 8px">响应截止 {{ order.slaResponseDue || '-' }} / 解决截止 {{ order.slaResolveDue || '-' }}</span>
          </el-descriptions-item>
          <el-descriptions-item label="维修工时">{{ order.repairHours != null ? order.repairHours + ' h' : '-' }}</el-descriptions-item>
          <el-descriptions-item label="客户满意度" :span="2">
            <template v-if="order.satisfactionScore">
              <el-rate :model-value="order.satisfactionScore" disabled />
              <span style="margin-left: 10px">{{ order.satisfactionScore }} 星</span>
              <span v-if="order.satisfactionComment" class="muted" style="margin-left: 10px">「{{ order.satisfactionComment }}」</span>
              <span class="muted" style="margin-left: 8px">{{ order.ratedAt }}</span>
            </template>
            <span v-else class="muted">{{ order.status === '已归档' ? '待上报人评价' : '归档后可评价' }}</span>
          </el-descriptions-item>
          <el-descriptions-item label="故障描述" :span="2">
            <div class="pre-wrap">{{ order.description }}</div>
          </el-descriptions-item>
          <el-descriptions-item v-if="order.repairResult" label="维修过程与结果" :span="2">
            <div class="pre-wrap">{{ order.repairResult }}</div>
          </el-descriptions-item>
        </el-descriptions>

        <template v-if="order.imageUrl">
          <h3 class="panel-title" style="margin-top: 18px">现场照片</h3>
          <el-image :src="order.imageUrl" :preview-src-list="[order.imageUrl]" fit="cover" class="scene-img" />
        </template>

        <h3 class="panel-title" style="margin-top: 18px">使用备件</h3>
        <el-table :data="order.parts || []" size="small" border empty-text="本次维修未登记备件消耗">
          <el-table-column prop="partName" label="备件名称" min-width="150">
            <template #default="{ row }">{{ row.partName || partMap[row.partId]?.name || ('备件 #' + row.partId) }}</template>
          </el-table-column>
          <el-table-column prop="quantity" label="数量" width="90" />
          <el-table-column prop="unit" label="单位" width="80">
            <template #default="{ row }">{{ row.unit || partMap[row.partId]?.unit }}</template>
          </el-table-column>
        </el-table>

        <template v-if="order.metrics && order.metrics.length">
          <h3 class="panel-title" style="margin-top: 18px">设备当前运行参数</h3>
          <el-table :data="order.metrics" size="small" border>
            <el-table-column prop="metricName" label="指标" />
            <el-table-column label="数值">
              <template #default="{ row }"><b>{{ row.metricValue }} {{ row.unit }}</b></template>
            </el-table-column>
            <el-table-column prop="collectedAt" label="采集时间" width="165" />
          </el-table>
        </template>
      </div>

      <div class="panel">
        <h3 class="panel-title">处理记录</h3>
        <el-timeline>
          <el-timeline-item
            v-for="log in order.logs || []"
            :key="log.id"
            :timestamp="log.createdAt"
            :type="LOG_TYPES[log.action] || 'primary'"
            placement="top"
          >
            <div class="log-title">{{ ACTION_LABELS[log.action] || log.action }} · {{ log.operatorName }}</div>
            <div class="log-detail" v-if="log.detail">{{ log.detail }}</div>
          </el-timeline-item>
        </el-timeline>
      </div>
    </div>

    <!-- 运维经验卡（归档自动生成，可补充根因后提交审核发布） -->
    <div v-if="order.status === '已归档' && store.hasRole('ADMIN', 'DISPATCHER', 'ENGINEER')" class="panel" style="margin-top: 16px">
      <div class="collab-head">
        <h3 class="panel-title" style="margin: 0">
          运维经验卡
          <el-tag v-if="caseInfo" size="small" :type="caseInfo.status === '已发布' ? 'success' : caseInfo.status === '待审核' ? 'warning' : 'info'" effect="plain" style="margin-left: 8px">{{ caseInfo.status }}</el-tag>
        </h3>
        <div>
          <el-button v-if="!caseInfo" size="small" type="primary" :loading="caseLoading" @click="generateCase">生成经验卡</el-button>
          <el-button v-else size="small" type="primary" plain @click="$router.push({ path: '/experience', query: { caseId: caseInfo.id } })">
            {{ (caseInfo.status === '待完善' || caseInfo.status === '已退回') ? '补充根因并提交' : '查看完整经验卡' }}
          </el-button>
        </div>
      </div>
      <template v-if="caseInfo">
        <el-descriptions :column="2" border size="small">
          <el-descriptions-item label="案例编号">{{ caseInfo.caseNo }}</el-descriptions-item>
          <el-descriptions-item label="知识库">{{ caseInfo.kbDocId ? '已发布 · 文档 #' + caseInfo.kbDocId : '审核发布后入知识库与图谱' }}</el-descriptions-item>
          <el-descriptions-item label="实际根因" :span="2">{{ caseInfo.rootCause || '待工程师补充' }}</el-descriptions-item>
          <el-descriptions-item label="可复用建议" :span="2">{{ caseInfo.reusableAdvice || '待补充' }}</el-descriptions-item>
          <el-descriptions-item v-if="caseInfo.aiConclusion" label="AI 诊断快照" :span="2">
            <div class="pre-wrap">{{ caseInfo.aiConclusion.slice(0, 260) }}{{ caseInfo.aiConclusion.length > 260 ? '…' : '' }}</div>
          </el-descriptions-item>
        </el-descriptions>
      </template>
      <div v-else class="muted" style="font-size:12.5px">归档后会自动生成结构化经验卡草稿；若历史工单尚未生成，可点击「生成经验卡」补建。</div>
    </div>

    <!-- 跨部门协作调度 -->
    <div class="panel" style="margin-top: 16px">
      <div class="collab-head">
        <h3 class="panel-title" style="margin: 0">跨部门协作调度</h3>
        <el-button v-if="store.hasRole('ADMIN', 'DISPATCHER')" size="small" type="warning" plain @click="openCollab">＋ 发起跨部门协作</el-button>
      </div>
      <el-table :data="collabs" size="small" border empty-text="暂无跨部门协作任务（可向设备动力部、电气自动化部、安全环保部、生产调度部、信息技术部发起协作）">
        <el-table-column prop="deptName" label="协作部门" width="120" />
        <el-table-column prop="task" label="协作任务" min-width="220" />
        <el-table-column label="对接人" width="110"><template #default="{ row }">{{ row.contact || '-' }}</template></el-table-column>
        <el-table-column label="状态" width="90">
          <template #default="{ row }">
            <el-tag size="small" :type="row.status === '已完成' ? 'success' : (row.status === '处理中' ? 'primary' : 'warning')">{{ row.status }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column prop="creatorName" label="发起人" width="90" />
        <el-table-column prop="createdAt" label="发起时间" width="160" />
        <el-table-column v-if="store.hasRole('ADMIN', 'DISPATCHER')" label="操作" width="150">
          <template #default="{ row }">
            <el-button v-if="row.status === '待响应'" link type="primary" size="small" @click="changeCollab(row, '处理中')">开始处理</el-button>
            <el-button v-if="row.status !== '已完成'" link type="success" size="small" @click="changeCollab(row, '已完成')">标记完成</el-button>
            <span v-else class="muted">{{ (row.doneAt || '').slice(5, 16) }} 完成</span>
          </template>
        </el-table-column>
      </el-table>
    </div>

    <!-- 跨部门协作新增 -->
    <el-dialog v-model="collabVisible" title="发起跨部门协作调度" width="500px">
      <el-form label-width="92px">
        <el-form-item label="协作部门" required>
          <el-select v-model="collabForm.deptCode" placeholder="选择部门" style="width: 100%">
            <el-option v-for="d in depts" :key="d.code" :label="d.name" :value="d.code" />
          </el-select>
        </el-form-item>
        <el-form-item label="协作任务" required>
          <el-input v-model="collabForm.task" type="textarea" :rows="3" maxlength="200" show-word-limit placeholder="如：立即断电并检查主回路，配合隔离故障点" />
        </el-form-item>
        <el-form-item label="对接人">
          <el-input v-model="collabForm.contact" placeholder="可选，如：电气值班 张工" maxlength="40" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="collabVisible = false">取消</el-button>
        <el-button type="warning" :loading="collabSaving" @click="submitCollab">发起协作</el-button>
      </template>
    </el-dialog>

    <!-- 智能派单 / 派单 -->
    <el-dialog v-model="assignVisible" title="智能派单推荐（负载 + 经验 + 满意度综合打分）" width="680px">
      <div v-loading="recLoading">
        <p class="muted" style="margin-top: 0">{{ recData.strategy || '正在计算推荐得分…' }}</p>
        <el-table :data="recCandidates" size="small" border highlight-current-row @row-click="(r) => { assignForm.assigneeId = r.userId }" style="cursor: pointer; margin-bottom: 12px">
          <el-table-column label="" width="44">
            <template #default="{ row }">
              <el-radio :model-value="assignForm.assigneeId" :value="row.userId" @change="assignForm.assigneeId = row.userId"><span /></el-radio>
            </template>
          </el-table-column>
          <el-table-column label="推荐" width="66">
            <template #default="{ row }"><el-tag :type="row.rank === 1 ? 'success' : 'info'" size="small">#{{ row.rank }}</el-tag></template>
          </el-table-column>
          <el-table-column prop="realName" label="工程师" width="90" />
          <el-table-column label="综合得分" width="88"><template #default="{ row }"><b>{{ row.score }}</b></template></el-table-column>
          <el-table-column prop="activeCount" label="在办" width="56" />
          <el-table-column prop="categoryArchived" label="同类经验" width="80" />
          <el-table-column label="推荐理由" min-width="200">
            <template #default="{ row }">{{ (row.reasons || []).join('；') }}</template>
          </el-table-column>
        </el-table>
      </div>
      <el-form label-width="110px">
        <el-form-item label="手动指定工程师">
          <el-select v-model="assignForm.assigneeId" placeholder="选择工程师（也可点击上方推荐行）" style="width: 100%">
            <el-option v-for="e in engineers" :key="e.id" :label="`${e.realName}（${e.username}）`" :value="e.id" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="assignVisible = false">取消</el-button>
        <el-button type="success" plain :loading="acting" @click="doAutoAssign">一键智能派单（选最高分）</el-button>
        <el-button type="primary" :loading="acting" @click="doAssign">确认派单</el-button>
      </template>
    </el-dialog>

    <!-- 满意度评价 -->
    <el-dialog v-model="rateVisible" title="工单满意度评价" width="460px">
      <el-form label-width="80px">
        <el-form-item label="服务评分" required>
          <el-rate v-model="rateForm.score" :texts="['很不满意', '不满意', '一般', '满意', '非常满意']" show-text />
        </el-form-item>
        <el-form-item label="评价留言">
          <el-input v-model="rateForm.comment" type="textarea" :rows="3" maxlength="200" show-word-limit placeholder="对维修速度、维修质量、服务态度的评价（可选）" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="rateVisible = false">取消</el-button>
        <el-button type="primary" :loading="acting" @click="doRate">提交评价</el-button>
      </template>
    </el-dialog>

    <!-- 完成维修 -->
    <el-dialog v-model="completeVisible" title="填写维修记录" width="620px">
      <el-form label-width="96px">
        <el-form-item label="维修过程与结果" required>
          <el-input v-model="completeForm.repairResult" type="textarea" :rows="4" placeholder="填写故障原因、处理步骤、更换部件、修复后验证情况" />
        </el-form-item>
        <el-form-item label="维修工时(h)">
          <el-input-number v-model="completeForm.repairHours" :min="0" :max="200" :step="0.5" :precision="1" />
        </el-form-item>
        <el-form-item label="消耗备件">
          <div style="width: 100%">
            <div v-for="(p, idx) in completeForm.parts" :key="idx" class="part-row">
              <el-select v-model="p.partId" placeholder="选择备件" style="flex: 1" @change="(v) => onPartSelect(idx, v)">
                <el-option v-for="sp in spareParts" :key="sp.id" :label="`${sp.name}（库存 ${sp.stock} ${sp.unit}）`" :value="sp.id" :disabled="sp.stock <= 0" />
              </el-select>
              <el-input-number v-model="p.quantity" :min="1" :max="p.max || 99" style="width: 120px" />
              <el-button link type="danger" @click="completeForm.parts.splice(idx, 1)">移除</el-button>
            </div>
            <el-button size="small" @click="completeForm.parts.push({ partId: null, quantity: 1, max: 99 })">+ 添加备件</el-button>
          </div>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="completeVisible = false">取消</el-button>
        <el-button type="primary" :loading="acting" @click="doComplete">提交维修结果</el-button>
      </template>
    </el-dialog>

    <!-- 取消 -->
    <el-dialog v-model="cancelVisible" title="取消工单" width="440px">
      <el-input v-model="cancelReason" type="textarea" :rows="3" placeholder="请填写取消原因" />
      <template #footer>
        <el-button @click="cancelVisible = false">返回</el-button>
        <el-button type="danger" :loading="acting" @click="doCancel">确认取消</el-button>
      </template>
    </el-dialog>

    <!-- AI 建议 -->
    <el-dialog v-model="aiVisible" title="AI 诊断建议（仅供参考）" width="700px">
      <div v-if="aiResult" class="ai-box">
        <div class="muted" style="margin-bottom: 8px">
          模式：{{ aiResult.mode || '-' }} <span v-if="aiResult.cached">· 命中缓存</span>
          <span v-if="aiResult.duration_ms">· 耗时 {{ aiResult.duration_ms }} ms</span>
          <span v-if="aiResult.orchestration?.fallback" style="color: #b0741f"> · 离线抽取式降级（知识库引用可追溯）</span>
        </div>
        <div v-if="(aiResult.agent_trace || []).length" class="ai-trace-box">
          <div class="ai-trace-title">
            Agent 协作链路
            <span class="muted">{{ aiResult.orchestration?.summary || '任务规划 → 查询重写 → 路由 → 混合检索 → 生成 → 反思校验 → 输出审计' }}</span>
          </div>
          <div v-for="(s, i) in aiResult.agent_trace" :key="i" class="ai-trace-step">
            <b>{{ i + 1 }}. {{ s.agent }}</b>
            <span class="muted">{{ s.summary }}</span>
            <em>{{ s.status }}<template v-if="s.duration_ms"> · {{ s.duration_ms }}ms</template></em>
          </div>
          <div v-if="aiResult.orchestration?.needs_human_review" class="muted" style="margin-top:4px;color:#b0741f">存在遗留校验问题，请结合人工复核后再执行维修操作。</div>
        </div>
        <div class="pre-wrap ai-answer">{{ aiResult.answer }}</div>
        <div v-if="(aiResult.citations || []).length" class="cite-list">
          <div class="cite-title">知识来源</div>
          <div v-for="(c, i) in aiResult.citations" :key="i" class="cite-item">
            <b>[{{ i + 1 }}] {{ c.title }}</b>
            <span class="muted"> · 相关度 {{ c.score ?? c.hybrid_score ?? '-' }}</span>
            <div class="muted cite-text">{{ (c.content || '').slice(0, 120) }}…</div>
          </div>
        </div>
      </div>
      <template #footer>
        <el-button @click="aiVisible = false">关闭</el-button>
        <template v-if="aiResult?.messageId">
          <el-button link type="success" :disabled="aiFbDone === '采纳'" @click="feedbackAi('采纳')">有帮助</el-button>
          <el-button link type="warning" :disabled="aiFbDone === '纠正'" @click="feedbackAi('纠正')">纠正回答</el-button>
          <el-button link type="danger" :disabled="aiFbDone === '无用'" @click="feedbackAi('无用')">无帮助</el-button>
        </template>
        <span v-if="aiFbDone" class="muted" style="font-size:12px;margin:0 8px">已反馈：{{ aiFbDone }}</span>
        <el-button type="primary" @click="$router.push({ path: '/ai', query: { deviceId: order.deviceId, orderId: order.id, q: order.title } })">前往 AI 诊断页继续追问</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup>
import { computed, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore, STATUS_LABELS, STATUS_TAG_TYPE, URGENCY_TAG_TYPE, ACTION_LABELS } from '../stores/user'
// 跨部门协作数据
import {
  getWorkOrder, assignWorkOrder, acceptWorkOrder, completeWorkOrder, archiveWorkOrder, cancelWorkOrder,
  getEngineers, getSpareParts, askAi, rateWorkOrder, getDispatchRecommend, autoAssignWorkOrder,
  getOrderCollabs, createCollab, updateCollabStatus, getCollabDepts,
  createOpsCaseFromOrder, getOpsCaseByOrder, submitAiFeedback
} from '../api'

const route = useRoute()
const router = useRouter()
const store = useUserStore()
const LOG_TYPES = { CREATE: 'danger', ASSIGN: 'warning', ACCEPT: 'primary', COMPLETE: 'primary', ARCHIVE: 'success', CANCEL: 'info', RATE: 'warning', COLLAB: 'warning' }
const STEP_INDEX = { 待派单: 0, 待接单: 1, 维修中: 2, 待验收: 3, 已归档: 5 }

const loading = ref(false)
const acting = ref(false)
const order = reactive({})
const partMap = reactive({})

const stepActive = computed(() => STEP_INDEX[order.status] ?? 0)
const isMe = (id) => order.assigneeId && store.user?.id === order.assigneeId
const canAssign = computed(() => order.status === '待派单' && store.hasRole('ADMIN', 'DISPATCHER'))
const canAccept = computed(() => order.status === '待接单' && (store.isAdmin || isMe()))
const canComplete = computed(() => order.status === '维修中' && (store.isAdmin || isMe()))
const canArchive = computed(() => order.status === '待验收' && store.hasRole('ADMIN', 'DISPATCHER'))
const canCancel = computed(() => ['待派单', '待接单'].includes(order.status) && store.hasRole('ADMIN', 'DISPATCHER'))
const canRate = computed(() => order.status === '已归档' && !order.satisfactionScore && (store.isAdmin || order.reporterId === store.user?.id))

const assignVisible = ref(false)
const engineers = ref([])
const assignForm = reactive({ assigneeId: null })
const recData = ref({})
const recLoading = ref(false)
const recCandidates = computed(() => recData.value.candidates || [])

const rateVisible = ref(false)
const rateForm = reactive({ score: 5, comment: '' })

const completeVisible = ref(false)
const spareParts = ref([])
const completeForm = reactive({ repairResult: '', repairHours: 1, parts: [] })

const cancelVisible = ref(false)
const cancelReason = ref('')

const aiVisible = ref(false)
const aiLoading = ref(false)
const aiResult = ref(null)
const aiFbDone = ref('')
const caseInfo = ref(null)
const caseLoading = ref(false)

const collabs = ref([])
const depts = ref([])
const collabVisible = ref(false)
const collabSaving = ref(false)
const collabForm = reactive({ deptCode: '', task: '', contact: '' })

async function loadCollabs() {
  try {
    collabs.value = await getOrderCollabs(route.params.id)
  } catch (e) { collabs.value = [] }
}

function openCollab() {
  if (!depts.value.length) {
    getCollabDepts().then((d) => { depts.value = d || [] }).catch(() => {})
  }
  collabForm.deptCode = ''
  collabForm.task = ''
  collabForm.contact = ''
  collabVisible.value = true
}

async function submitCollab() {
  if (!collabForm.deptCode) return ElMessage.warning('请选择协作部门')
  if (!collabForm.task.trim()) return ElMessage.warning('请填写协作任务')
  collabSaving.value = true
  try {
    await createCollab(order.id, { ...collabForm })
    ElMessage.success('已发起跨部门协作调度')
    collabVisible.value = false
    await loadCollabs()
    await load()
  } finally {
    collabSaving.value = false
  }
}

async function changeCollab(row, status) {
  await updateCollabStatus(row.id, { status })
  ElMessage.success(status === '已完成' ? '协作任务已完成' : '协作任务已开始处理')
  await loadCollabs()
  await load()
}

async function load() {
  loading.value = true
  try {
    const data = await getWorkOrder(route.params.id)
    Object.keys(order).forEach((k) => delete order[k])
    Object.assign(order, data)
    if ((data.parts || []).length) {
      try {
        const list = await getSpareParts()
        list.forEach((p) => { partMap[p.id] = p })
      } catch (e) { /* ignore */ }
    }
    await loadCaseInfo(data)
    loadCollabs()
  } finally {
    loading.value = false
  }
}

async function loadCaseInfo(data) {
  caseInfo.value = null
  if (!data || data.status !== '已归档' || !store.hasRole('ADMIN', 'DISPATCHER', 'ENGINEER')) return
  try { caseInfo.value = await getOpsCaseByOrder(data.id) } catch (e) { caseInfo.value = null }
}

async function generateCase() {
  caseLoading.value = true
  try {
    caseInfo.value = await createOpsCaseFromOrder(order.id)
    ElMessage.success('已生成运维经验卡草稿，请补充实际根因与维修步骤后提交审核')
  } finally { caseLoading.value = false }
}

async function feedbackAi(action) {
  if (!aiResult.value?.messageId) return
  let payload = { action }
  if (action === '纠正') {
    try {
      const res = await ElMessageBox.prompt('请填写正确的处理结论或步骤（将同步进入待训练样本池）：', '纠正 AI 回答', { confirmButtonText: '提交纠正', cancelButtonText: '取消', inputValue: '' })
      if (!res.value || !res.value.trim()) return ElMessage.warning('请填写纠正内容')
      payload.correctedAnswer = res.value.trim()
    } catch (e) { return }
  } else if (action === '无用') {
    payload.reasonCode = '回答有误'
  }
  await submitAiFeedback(aiResult.value.messageId, payload)
  aiFbDone.value = action
  ElMessage.success('反馈已记录，并进入学习样本池待审核')
}

async function openAssign() {
  assignForm.assigneeId = null
  assignVisible.value = true
  recData.value = {}
  if (!engineers.value.length) {
    try { engineers.value = await getEngineers() } catch (e) { /* ignore */ }
  }
  recLoading.value = true
  try {
    const rec = await getDispatchRecommend(order.id)
    recData.value = rec
    if (rec.best) assignForm.assigneeId = rec.best.userId
  } catch (e) { /* 推荐失败仍允许手动派单 */ } finally {
    recLoading.value = false
  }
}

async function doAutoAssign() {
  acting.value = true
  try {
    const res = await autoAssignWorkOrder(order.id)
    ElMessage.success(`已智能派单给 ${res.assigneeName || '推荐工程师'}`)
    assignVisible.value = false
    await load()
  } finally { acting.value = false }
}

function openRate() {
  rateForm.score = 5
  rateForm.comment = ''
  rateVisible.value = true
}

async function doRate() {
  if (!rateForm.score || rateForm.score < 1) { ElMessage.warning('请选择 1~5 星评分'); return }
  acting.value = true
  try {
    await rateWorkOrder(order.id, { score: rateForm.score, comment: rateForm.comment })
    ElMessage.success('感谢您的满意度评价！')
    rateVisible.value = false
    await load()
  } finally { acting.value = false }
}

async function doAssign() {
  if (!assignForm.assigneeId) { ElMessage.warning('请选择维修工程师'); return }
  acting.value = true
  try {
    await assignWorkOrder(order.id, assignForm.assigneeId)
    ElMessage.success('派单成功，等待工程师接单')
    assignVisible.value = false
    await load()
  } finally { acting.value = false }
}

async function doAccept() {
  await ElMessageBox.confirm('确认接单？接单后工单进入「维修中」，设备状态同步置为维修中。', '接单确认', { type: 'info' })
  acting.value = true
  try {
    await acceptWorkOrder(order.id)
    ElMessage.success('接单成功')
    await load()
  } finally { acting.value = false }
}

async function openComplete() {
  completeForm.repairResult = ''
  completeForm.repairHours = 1
  completeForm.parts = []
  completeVisible.value = true
  try { spareParts.value = await getSpareParts() } catch (e) { /* ignore */ }
}

function onPartSelect(idx, partId) {
  const sp = spareParts.value.find((p) => p.id === partId)
  completeForm.parts[idx].max = sp ? sp.stock : 99
}

async function doComplete() {
  if (!completeForm.repairResult.trim()) { ElMessage.warning('请填写维修过程与结果'); return }
  const parts = completeForm.parts.filter((p) => p.partId && p.quantity > 0).map((p) => ({ partId: p.partId, quantity: p.quantity }))
  acting.value = true
  try {
    await completeWorkOrder(order.id, { repairResult: completeForm.repairResult, repairHours: completeForm.repairHours, parts })
    ElMessage.success('维修结果已提交，工单进入待验收')
    completeVisible.value = false
    await load()
  } finally { acting.value = false }
}

async function doArchive() {
  await ElMessageBox.confirm('确认验收通过并归档？归档后设备状态将恢复为正常。', '验收归档', { type: 'success' })
  acting.value = true
  try {
    await archiveWorkOrder(order.id)
    await load()
    ElMessage.success(caseInfo.value ? '工单已归档，已自动生成运维经验卡草稿（待补充实际根因）' : '工单已归档')
  } finally { acting.value = false }
}

function openCancel() {
  cancelReason.value = ''
  cancelVisible.value = true
}

async function doCancel() {
  acting.value = true
  try {
    await cancelWorkOrder(order.id, cancelReason.value)
    ElMessage.success('工单已取消')
    cancelVisible.value = false
    await load()
  } finally { acting.value = false }
}

async function aiAssist() {
  aiResult.value = null
  aiFbDone.value = ''
  aiVisible.value = true
  aiLoading.value = true
  try {
    const question = `设备${order.deviceName || ''}故障：${order.title}。现象：${order.description || ''} 可能的原因和排查步骤是什么？`
    aiResult.value = await askAi({ question, deviceId: order.deviceId, workOrderId: order.id })
  } catch (e) {
    aiVisible.value = false
  } finally {
    aiLoading.value = false
  }
}

watch(() => route.params.id, (v) => { if (v) load() })
onMounted(load)
</script>

<style scoped>
.head-panel { padding-bottom: 22px; }
.head-row { display: flex; justify-content: space-between; align-items: flex-start; gap: 16px; flex-wrap: wrap; }
.wo-title { margin: 10px 0 6px; font-size: 20px; display: flex; align-items: center; flex-wrap: wrap; }
.head-actions { display: flex; gap: 8px; flex-wrap: wrap; }
.grid-main { display: grid; grid-template-columns: minmax(0, 1.55fr) minmax(0, 1fr); gap: 14px; align-items: start; }
.pre-wrap { white-space: pre-wrap; line-height: 1.75; word-break: break-word; }
.scene-img { width: 260px; height: 180px; border-radius: 10px; border: 1px solid #eadfd0; }
.log-title { font-weight: 600; font-size: 13.5px; }
.log-detail { margin-top: 4px; font-size: 12.5px; color: #6b5f54; line-height: 1.6; white-space: pre-wrap; }
.part-row { display: flex; gap: 8px; align-items: center; margin-bottom: 8px; }
.ai-box { max-height: 60vh; overflow-y: auto; }
.ai-trace-box { border: 1px solid #eadfd0; background: #fffdf9; border-radius: 10px; padding: 10px 12px; margin-bottom: 10px; }
.ai-trace-title { font-weight: 700; color: #5b141b; font-size: 13px; margin-bottom: 6px; display: flex; gap: 8px; flex-wrap: wrap; align-items: baseline; }
.ai-trace-title .muted { font-weight: 400; font-size: 11.5px; }
.ai-trace-step { display: flex; gap: 8px; align-items: baseline; padding: 3px 0; font-size: 12px; border-bottom: 1px dashed #f0e6d8; }
.ai-trace-step:last-child { border-bottom: none; }
.ai-trace-step b { flex: 0 0 150px; color: #3d342c; }
.ai-trace-step .muted { flex: 1; }
.ai-trace-step em { font-style: normal; color: #8a7b6b; white-space: nowrap; }
.ai-answer { background: #faf7f2; border: 1px solid #eadfd0; border-radius: 10px; padding: 14px 16px; font-size: 13.5px; }
.cite-list { margin-top: 14px; }
.cite-title { font-weight: 700; margin-bottom: 6px; color: #5b141b; }
.cite-item { padding: 8px 10px; border-left: 3px solid #c99a4b; background: #fcf9f4; margin-bottom: 6px; font-size: 12.5px; }
.cite-text { margin-top: 2px; line-height: 1.6; }
@media (max-width: 1200px) { .grid-main { grid-template-columns: 1fr; } }
.collab-head { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; }
</style>