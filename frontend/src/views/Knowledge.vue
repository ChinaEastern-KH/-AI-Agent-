<template>
  <div class="page">
    <div class="grid-kb">
      <div class="panel">
        <div class="toolbar">
          <el-input v-model="keyword" placeholder="搜索文档标题 / 来源类型" clearable style="width: 220px" @keyup.enter="load" @clear="load" />
          <el-button type="primary" @click="load">查询</el-button>
          <div class="spacer"></div>
          <el-button v-if="store.isAdmin" :loading="reindexing" @click="doReindex">重建向量索引</el-button>
          <el-button v-if="store.hasRole('ADMIN', 'DISPATCHER')" :loading="extracting" @click="doExtractTriples">LLM 抽取原因/方案</el-button>
          <el-button @click="openTriples">查看三元组</el-button>
          <el-button v-if="store.isAdmin" type="primary" @click="openCreate">+ 新增文档</el-button>
        </div>

        <el-table :data="docs" v-loading="loading" stripe>
          <el-table-column prop="title" label="文档标题" min-width="220" show-overflow-tooltip />
          <el-table-column prop="sourceType" label="来源类型" width="100">
            <template #default="{ row }"><el-tag size="small" effect="plain">{{ row.sourceType }}</el-tag></template>
          </el-table-column>
          <el-table-column prop="fileName" label="文件名" min-width="180" show-overflow-tooltip />
          <el-table-column prop="chunkCount" label="切片数" width="80" />
          <el-table-column prop="contentLength" label="字数" width="80" />
          <el-table-column label="索引" width="84">
            <template #default="{ row }">
              <el-tag size="small" :type="row.indexed ? 'success' : 'info'">{{ row.indexed ? '已索引' : '未索引' }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="操作" width="180" fixed="right">
            <template #default="{ row }">
              <el-button link type="primary" @click="openView(row)">查看</el-button>
              <el-button v-if="store.isAdmin" link type="primary" @click="openEdit(row)">编辑</el-button>
              <el-button v-if="store.isAdmin" link type="danger" @click="remove(row)">删除</el-button>
            </template>
          </el-table-column>
        </el-table>
      </div>

      <div class="panel test-panel">
        <h3 class="panel-title">混合检索测试</h3>
        <p class="muted" style="margin-top: -6px">向量余弦相似度 0.75 + 关键词重叠 0.25 重排，直接观察 Top-K 命中片段。</p>
        <el-input v-model="testQuery" type="textarea" :rows="3" placeholder="输入检索问题，如：空压机排气温度高 冷却器 积灰" style="margin-top: 10px" />
        <el-button type="primary" :loading="testing" style="margin-top: 10px; width: 100%" @click="doSearch">检索</el-button>
        <div v-if="hits.length" class="hits">
          <div v-for="(h, i) in hits" :key="i" class="hit">
            <div class="hit-head">
              <span class="hit-no">#{{ i + 1 }}</span>
              <b>{{ h.title }}</b>
            </div>
            <div class="hit-score">
              <el-tag size="small" type="warning" effect="plain">混合 {{ fmt(h.hybridScore ?? h.hybrid_score) }}</el-tag>
              <el-tag size="small" effect="plain">余弦 {{ fmt(h.score) }}</el-tag>
              <el-tag size="small" effect="plain">关键词 {{ fmt(h.keywordOverlap ?? h.keyword_overlap) }}</el-tag>
              <el-tag size="small" effect="plain">切片 #{{ (h.chunkIndex ?? 0) + 1 }}</el-tag>
            </div>
            <div class="hit-text">{{ h.content }}</div>
          </div>
        </div>
      </div>
    </div>

    <!-- 查看 -->
    <el-drawer v-model="viewVisible" :title="viewDoc.title || '文档内容'" size="620px">
      <div v-if="viewDoc.doc">
        <div class="muted" style="margin-bottom: 10px">
          来源：{{ viewDoc.doc.sourceType }} · 字数 {{ viewDoc.doc.contentLength }} · 切片 {{ viewDoc.chunks?.length || 0 }} 个
        </div>
        <pre class="doc-content">{{ viewDoc.doc.content }}</pre>
        <h4 style="margin: 16px 0 8px">切片列表</h4>
        <div v-for="c in viewDoc.chunks || []" :key="c.id" class="chunk-item">
          <div class="chunk-head">切片 #{{ c.chunkIndex + 1 }} · {{ c.charCount }} 字</div>
          <div class="chunk-text">{{ c.content }}</div>
        </div>
      </div>
    </el-drawer>

    <!-- 新增/编辑 -->
    <el-dialog v-model="formVisible" :title="form.id ? '编辑文档' : '新增文档'" width="760px">
      <el-form :model="form" :rules="rules" ref="formRef" label-width="92px">
        <el-row :gutter="14">
          <el-col :span="14">
            <el-form-item label="文档标题" prop="title"><el-input v-model="form.title" /></el-form-item>
          </el-col>
          <el-col :span="10">
            <el-form-item label="来源类型" prop="sourceType">
              <el-select v-model="form.sourceType" style="width: 100%">
                <el-option v-for="t in SOURCE_TYPES" :key="t" :label="t" :value="t" />
              </el-select>
            </el-form-item>
          </el-col>
        </el-row>
        <el-form-item label="文件名"><el-input v-model="form.fileName" placeholder="如：09_新增设备维护手册.md" /></el-form-item>
        <el-form-item label="文档正文" prop="content">
          <el-input v-model="form.content" type="textarea" :rows="14" placeholder="粘贴设备手册、点检规程、故障案例等文本，保存后自动切片并向量化入库" />
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="formVisible = false">取消</el-button>
        <el-button type="primary" :loading="saving" @click="save">保存并入知识库</el-button>
      </template>
    </el-dialog>

    <!-- 知识图谱三元组（LLM 抽取的 故障-原因-维修方案） -->
    <el-dialog v-model="triplesVisible" title="知识图谱三元组：故障原因 / 维修方案（LLM 自动抽取）" width="920px">
      <div class="triple-toolbar">
        <el-input v-model="tripleFault" placeholder="按故障/原因/方案关键词筛选，如：轴承" clearable style="width: 260px" @keyup.enter="loadTriples" @clear="loadTriples" />
        <el-button type="primary" @click="loadTriples">查询</el-button>
        <span class="muted">共 {{ triples.length }} 条；由大模型从知识切片抽取并写入 knowledge_triple，重建图谱后生成 Cause / Solution 节点</span>
      </div>
      <el-table :data="triples" v-loading="triplesLoading" size="small" border max-height="460" empty-text="暂无三元组，可点击「LLM 抽取原因/方案」生成">
        <el-table-column prop="faultName" label="故障类型" width="120" />
        <el-table-column prop="cause" label="可能原因" min-width="220" show-overflow-tooltip />
        <el-table-column prop="solution" label="维修方案" min-width="240" show-overflow-tooltip />
        <el-table-column prop="docTitle" label="来源文档" width="180" show-overflow-tooltip />
        <el-table-column prop="method" label="方式" width="140" show-overflow-tooltip />
      </el-table>
      <template #footer><el-button @click="triplesVisible = false">关闭</el-button></template>
    </el-dialog>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useUserStore } from '../stores/user'
import {
  getKnowledgeDocs, getKnowledgeDoc, createKnowledgeDoc, updateKnowledgeDoc, deleteKnowledgeDoc,
  reindexKnowledge, searchKnowledge, extractGraphTriples, getGraphTriples
} from '../api'

const store = useUserStore()
const SOURCE_TYPES = ['设备手册', '维修规程', '历史工单', '专家经验', '安全规范', '工单复盘', '其他']

const loading = ref(false)
const docs = ref([])
const keyword = ref('')
const reindexing = ref(false)
const extracting = ref(false)
const triplesVisible = ref(false)
const triplesLoading = ref(false)
const triples = ref([])
const tripleFault = ref('')

async function doExtractTriples() {
  try {
    await ElMessageBox.confirm('将调用大模型从当前租户的知识切片中自动抽取「故障-原因-维修方案」三元组（约 37 个切片、分 19 个批次并发调用，预计 20~60 秒），是否继续？', 'LLM 自动抽取图谱三元组', { type: 'info' })
  } catch (e) { return }
  extracting.value = true
  try {
    const res = await extractGraphTriples()
    ElMessage.success(`抽取完成：${res.triples} 条三元组，覆盖 ${res.faults} 类故障（${res.failedBatches || 0} 个批次失败）`)
    await openTriples()
  } finally { extracting.value = false }
}

async function loadTriples() {
  triplesLoading.value = true
  try {
    const res = await getGraphTriples(tripleFault.value || undefined)
    triples.value = (res.items || []).map((t) => ({
      faultName: t.fault_name || t.faultName, cause: t.cause, solution: t.solution,
      docTitle: t.doc_title || t.docTitle, method: t.method
    }))
  } finally { triplesLoading.value = false }
}

async function openTriples() {
  triplesVisible.value = true
  await loadTriples()
}

const testing = ref(false)
const testQuery = ref('')
const hits = ref([])

const viewVisible = ref(false)
const viewDoc = reactive({ doc: null, chunks: [] })

const formVisible = ref(false)
const formRef = ref()
const saving = ref(false)
const form = reactive({ id: null, title: '', sourceType: '设备手册', fileName: '', content: '' })
const rules = {
  title: [{ required: true, message: '请输入文档标题', trigger: 'blur' }],
  content: [{ required: true, min: 20, message: '正文不少于 20 字', trigger: 'blur' }]
}

function fmt(v) {
  return typeof v === 'number' ? v.toFixed(3) : (v ?? '-')
}

async function load() {
  loading.value = true
  try {
    docs.value = await getKnowledgeDocs({ keyword: keyword.value || undefined })
  } finally { loading.value = false }
}

async function doReindex() {
  reindexing.value = true
  try {
    const res = await reindexKnowledge()
    ElMessage.success(`重建完成：${res.success}/${res.docs} 篇，共 ${res.chunks} 个切片${res.failed ? '，失败 ' + res.failed + ' 篇' : ''}`)
    load()
  } finally { reindexing.value = false }
}

async function openView(row) {
  viewDoc.doc = null
  viewDoc.chunks = []
  viewVisible.value = true
  const res = await getKnowledgeDoc(row.id)
  viewDoc.doc = res.doc
  viewDoc.chunks = res.chunks || []
}

async function openEdit(row) {
  const res = await getKnowledgeDoc(row.id)
  Object.assign(form, { id: row.id, title: res.doc.title, sourceType: res.doc.sourceType, fileName: res.doc.fileName || '', content: res.doc.content })
  formVisible.value = true
}

function openCreate() {
  Object.assign(form, { id: null, title: '', sourceType: '设备手册', fileName: '', content: '' })
  formVisible.value = true
}

async function save() {
  await formRef.value.validate()
  saving.value = true
  try {
    if (form.id) {
      await updateKnowledgeDoc(form.id, { ...form })
      ElMessage.success('文档已更新并重新向量化')
    } else {
      await createKnowledgeDoc({ ...form })
      ElMessage.success('文档已入库并完成向量化')
    }
    formVisible.value = false
    load()
  } finally { saving.value = false }
}

async function remove(row) {
  await ElMessageBox.confirm(`确认删除文档「${row.title}」？删除后向量库同步移除。`, '删除确认', { type: 'warning' })
  await deleteKnowledgeDoc(row.id)
  ElMessage.success('已删除')
  load()
}

async function doSearch() {
  if (!testQuery.value.trim()) { ElMessage.warning('请输入检索问题'); return }
  testing.value = true
  try {
    const res = await searchKnowledge({ query: testQuery.value, topK: 5 })
    hits.value = res.hits || res.results || (Array.isArray(res) ? res : [])
  } finally { testing.value = false }
}

onMounted(load)
</script>

<style scoped>
.triple-toolbar { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; flex-wrap: wrap; }
.grid-kb { display: grid; grid-template-columns: minmax(0, 2.2fr) minmax(0, 1fr); gap: 14px; align-items: start; }
.test-panel { position: sticky; top: 0; }
.hits { margin-top: 12px; display: flex; flex-direction: column; gap: 10px; max-height: 520px; overflow-y: auto; }
.hit { border: 1px solid #eadfd0; border-radius: 10px; padding: 10px 12px; background: #fcfaf6; }
.hit-head { font-size: 13px; display: flex; gap: 6px; align-items: center; }
.hit-no { color: #a9792f; font-weight: 700; }
.hit-score { display: flex; gap: 6px; margin: 6px 0; flex-wrap: wrap; }
.hit-text { font-size: 12.5px; color: #5b4d41; line-height: 1.65; white-space: pre-wrap; }
.doc-content { white-space: pre-wrap; word-break: break-word; background: #faf7f2; border: 1px solid #eadfd0; border-radius: 10px; padding: 14px; font-family: inherit; line-height: 1.75; font-size: 13px; max-height: 320px; overflow-y: auto; }
.chunk-item { border: 1px solid #eadfd0; border-radius: 8px; padding: 8px 10px; margin-bottom: 8px; }
.chunk-head { font-size: 12px; font-weight: 700; color: #8c1d25; margin-bottom: 4px; }
.chunk-text { font-size: 12.5px; color: #5b4d41; white-space: pre-wrap; line-height: 1.6; }
@media (max-width: 1200px) { .grid-kb { grid-template-columns: 1fr; } .test-panel { position: static; } }
</style>