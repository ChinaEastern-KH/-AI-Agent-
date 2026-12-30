const ROLE_LABELS = {
  ADMIN: '系统管理员',
  DISPATCHER: '调度员',
  ENGINEER: '维修工程师',
  OPERATOR: '一线操作工'
}

const STATUS_LABELS = {
  WAITING_ASSIGN: '待派单',
  WAITING_ACCEPT: '待接单',
  REPAIRING: '维修中',
  WAITING_ARCHIVE: '待验收',
  ARCHIVED: '已归档',
  CANCELLED: '已取消'
}

const STATUS_TAG = {
  '待派单': 'tag-red',
  '待接单': 'tag-orange',
  '维修中': 'tag-blue',
  '待验收': 'tag-purple',
  '已归档': 'tag-green',
  '已取消': 'tag-gray'
}

const ACTION_LABELS = {
  CREATE: '上报故障',
  ASSIGN: '派单',
  ACCEPT: '接单',
  COMPLETE: '维修完成',
  ARCHIVE: '归档',
  CANCEL: '取消',
  RATE: '满意度评价',
  COLLAB: '跨部门协作'
}

function roleText(roles) {
  if (!roles || !roles.length) return ''
  return roles.map((r) => ROLE_LABELS[r] || r).join(' / ')
}

function hasRole(user, ...roles) {
  const own = (user && user.roles) || []
  return roles.some((r) => own.indexOf(r) >= 0)
}

module.exports = { ROLE_LABELS, STATUS_LABELS, STATUS_TAG, ACTION_LABELS, roleText, hasRole }