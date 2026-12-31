<template>
  <div class="page">
    <div class="panel">
      <div class="notif-head">
        <div>
          <h3 class="panel-title">统一通知中心</h3>
          <p class="muted">SLA 超时升级、设备风险提醒、维保提醒与运维公告统一汇聚，按当前账号展示未读/已读消息。</p>
        </div>
        <div class="notif-actions">
          <el-tag type="danger" effect="dark" round>未读 {{ summary.unread }}</el-tag>
          <el-tag type="info" effect="plain" round>全部 {{ summary.total }}</el-tag>
          <el-button size="small" @click="load">刷新</el-button>
          <el-button size="small" type="primary" plain :disabled="!summary.unread" @click="readAll">全部标为已读</el-button>
        </div>
      </div>
      <div class="toolbar" style="margin-top: 10px">
        <el-select v-model="query.status" placeholder="阅读状态" clearable style="width: 130px" @change="load">
          <el-option label="未读" value="未读" />
          <el-option label="已读" value="已读" />
        </el-select>
        <el-select v-model="query.type" placeholder="通知类型" clearable style="width: 140px" @change="load">
          <el-option v-for="t in TYPES" :key="t" :label="t" :value="t" />
        </el-select>
        <div class="spacer"></div>
        <span class="muted">分类未读：</span>
        <el-tag v-for="(v, k) in summary.unreadByType" :key="k" size="small" effect="plain" style="margin-right: 6px">{{ k }} {{ v }}</el-tag>
      </div>

      <div v-loading="loading" class="notif-list">
        <div v-if="!rows.length && !loading" class="empty muted">暂无通知消息</div>
        <div v-for="n in rows" :key="n.id" class="notif-card" :class="{ unread: n.status === '未读' }">
          <div class="notif-main">
            <div class="notif-title-row">
              <el-tag size="small" :type="levelType(n.level)" effect="dark">{{ n.level }}</el-tag>
              <el-tag size="small" type="info" effect="plain">{{ n.type }}</el-tag>
              <span class="notif-title">{{ n.title }}</span>
              <span class="muted notif-time">{{ n.createdAt }}</span>
            </div>
            <div class="notif-content">{{ n.content }}</div>
            <div class="notif-meta muted">
              <span>接收人：{{ n.userName || '-' }}</span>
              <span v-if="n.bizType">关联：{{ n.bizType }}{{ n.bizId ? ' #' + n.bizId : '' }}</span>
              <span v-if="n.readAt">已读时间：{{ n.readAt }}</span>
            </div>
          </div>
          <div class="notif-ops">
            <el-button v-if="n.link" size="small" link type="primary" @click="go(n.link)">查看详情</el-button>
            <el-button v-if="n.status === '未读'" size="small" link type="success" @click="markRead(n)">标为已读</el-button>
            <el-tag v-else size="small" type="info" effect="plain">已读</el-tag>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<script setup>
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { getNotifications, getNotificationSummary, readNotification, readAllNotifications } from '../api'

const router = useRouter()
const TYPES = ['SLA', '风险', '维保', '工单', '系统']
const loading = ref(false)
const rows = ref([])
const summary = reactive({ unread: 0, total: 0, unreadByType: {} })
const query = reactive({ status: '', type: '' })

function levelType(level) {
  if (level === '严重') return 'danger'
  if (level === '警告') return 'warning'
  return 'info'
}

async function load() {
  loading.value = true
  try {
    const params = { limit: 100 }
    if (query.status) params.status = query.status
    if (query.type) params.type = query.type
    const [list, sum] = await Promise.all([getNotifications(params), getNotificationSummary()])
    rows.value = list || []
    Object.assign(summary, { unread: 0, total: 0, unreadByType: {} }, sum || {})
  } finally {
    loading.value = false
  }
}

async function markRead(n) {
  await readNotification(n.id)
  ElMessage.success('已标为已读')
  load()
}

async function readAll() {
  await readAllNotifications()
  ElMessage.success('全部通知已标为已读')
  load()
}

function go(link) {
  if (link) router.push(link)
}

onMounted(load)
</script>

<style scoped>
.notif-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 12px; flex-wrap: wrap; }
.notif-head .panel-title { margin: 0 0 4px; }
.notif-head p { margin: 0; font-size: 12.5px; }
.notif-actions { display: flex; gap: 8px; align-items: center; flex-wrap: wrap; }
.notif-list { margin-top: 12px; display: flex; flex-direction: column; gap: 10px; }
.notif-card { display: flex; gap: 12px; justify-content: space-between; border: 1px solid #eee2d0; border-radius: 10px; padding: 12px 14px; background: #fffdf9; }
.notif-card.unread { border-left: 4px solid #8c1d25; background: #fff8f4; }
.notif-main { flex: 1; min-width: 0; }
.notif-title-row { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.notif-title { font-weight: 700; font-size: 14px; color: #2f2822; }
.notif-time { margin-left: auto; font-size: 12px; }
.notif-content { margin-top: 5px; font-size: 13px; color: #4a3f35; line-height: 1.55; word-break: break-word; }
.notif-meta { margin-top: 5px; font-size: 11.5px; display: flex; gap: 14px; flex-wrap: wrap; }
.notif-ops { display: flex; flex-direction: column; align-items: flex-end; gap: 4px; justify-content: center; flex: 0 0 auto; }
.empty { text-align: center; padding: 40px 0; }
</style>
