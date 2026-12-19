const BASE = '/api/tasks'

async function request(path, options = {}) {
  const isFormData = options.body instanceof FormData
  const headers = isFormData
    ? { ...(options.headers || {}) }
    : { 'Content-Type': 'application/json', ...(options.headers || {}) }

  const res = await fetch(`${BASE}${path}`, {
    credentials: 'include',
    ...options,
    headers,
  })

  if (res.status === 204) return null

  let data = null
  const text = await res.text()
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = { detail: text }
    }
  }

  if (!res.ok) {
    const msg =
      (data && (data.detail || data.message || data.error)) ||
      `خطای سرور (${res.status})`
    const err = new Error(typeof msg === 'string' ? msg : JSON.stringify(msg))
    err.status = res.status
    err.data = data
    throw err
  }

  return data
}

function qs(params = {}) {
  const sp = new URLSearchParams()
  Object.entries(params).forEach(([k, v]) => {
    if (v !== undefined && v !== null && v !== '') {
      sp.set(k, String(v))
    }
  })
  const s = sp.toString()
  return s ? `?${s}` : ''
}

// Health
export const getHealth = () => request('/health')

// Auth
export const login = (username, password) =>
  request('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  })

export const logout = () => request('/auth/logout', { method: 'POST' })
export const getMe = () => request('/auth/me')

// Users
export const listUsers = () => request('/users')
export const createUser = (payload) =>
  request('/users', { method: 'POST', body: JSON.stringify(payload) })
export const updateUser = (userId, payload) =>
  request(`/users/${userId}`, { method: 'PATCH', body: JSON.stringify(payload) })

// Departments & Workflows
export const listDepartments = () => request('/departments')
export const updateDepartmentSla = (deptId, sla_default_hours) =>
  request(`/departments/${deptId}`, {
    method: 'PATCH',
    body: JSON.stringify({ sla_default_hours }),
  })

export const getWorkflow = (departmentId) =>
  request(`/workflows/${departmentId}`)
export const addWorkflowStatus = (workflowId, payload) =>
  request(`/workflows/${workflowId}/statuses`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
export const updateWorkflowStatus = (statusId, payload) =>
  request(`/workflows/statuses/${statusId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
export const deleteWorkflowStatus = (statusId) =>
  request(`/workflows/statuses/${statusId}`, { method: 'DELETE' })

export const addWorkflowTransition = (workflowId, payload) =>
  request(`/workflows/${workflowId}/transitions`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
export const deleteWorkflowTransition = (transitionId) =>
  request(`/workflows/transitions/${transitionId}`, { method: 'DELETE' })

// Work Items
export const listItems = (filters = {}) => request(`/items${qs(filters)}`)
export const getItem = (itemId) => request(`/items/${itemId}`)
export const createItem = (payload) =>
  request('/items', { method: 'POST', body: JSON.stringify(payload) })
export const updateItem = (itemId, payload) =>
  request(`/items/${itemId}`, { method: 'PATCH', body: JSON.stringify(payload) })
export const deleteItem = (itemId) =>
  request(`/items/${itemId}`, { method: 'DELETE' })

export const transitionItem = (itemId, to_status_id, comment = '') =>
  request(`/items/${itemId}/transition`, {
    method: 'POST',
    body: JSON.stringify({ to_status_id, comment }),
  })

export const reorderItems = (items) =>
  request('/items/reorder', {
    method: 'POST',
    body: JSON.stringify({ items }),
  })

export const approveItem = (itemId, note = '') =>
  request(`/items/${itemId}/approve`, {
    method: 'POST',
    body: JSON.stringify({ note }),
  })

export const rejectItem = (itemId, note = '') =>
  request(`/items/${itemId}/reject`, {
    method: 'POST',
    body: JSON.stringify({ note }),
  })

export const routeAdvanceItem = (itemId, payload) =>
  request(`/items/${itemId}/route-advance`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })

// Routing Graphs
export const listRoutingGraphs = () => request('/routing-graphs')
export const createRoutingGraph = (payload) =>
  request('/routing-graphs', {
    method: 'POST',
    body: JSON.stringify(payload),
  })
export const updateRoutingGraph = (graphId, payload) =>
  request(`/routing-graphs/${graphId}`, {
    method: 'PUT',
    body: JSON.stringify(payload),
  })
export const deleteRoutingGraph = (graphId) =>
  request(`/routing-graphs/${graphId}`, { method: 'DELETE' })

// Team Chat
export const listChatContacts = () => request('/chat/contacts')
export const listChatMessages = (peerId) =>
  request(`/chat/messages${qs({ peer_id: peerId })}`)
export const sendChatMessage = ({ recipient_id, msg_type = 'text', body = '', file = null }) => {
  const fd = new FormData()
  fd.append('recipient_id', String(recipient_id))
  fd.append('msg_type', msg_type)
  fd.append('body', body || '')
  if (file) {
    fd.append('file', file)
  }
  return request('/chat/messages', { method: 'POST', body: fd })
}
export const getChatFileUrl = (msgId) => `${BASE}/chat/files/${msgId}`
export const getChatUnreadCount = () => request('/chat/unread-count')

// Sub-resources
export const addChecklist = (itemId, payload) =>
  request(`/items/${itemId}/checklists`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
export const toggleChecklist = (checklistId, is_done) =>
  request(`/checklists/${checklistId}`, {
    method: 'PATCH',
    body: JSON.stringify({ is_done }),
  })
export const deleteChecklist = (checklistId) =>
  request(`/checklists/${checklistId}`, { method: 'DELETE' })

export const addComment = (itemId, body) =>
  request(`/items/${itemId}/comments`, {
    method: 'POST',
    body: JSON.stringify({ body }),
  })

export const uploadAttachment = (itemId, file) => {
  const fd = new FormData()
  fd.append('file', file)
  return request(`/items/${itemId}/attachments`, { method: 'POST', body: fd })
}
export const getAttachmentUrl = (attachmentId) =>
  `${BASE}/attachments/${attachmentId}`

export const toggleWatch = (itemId) =>
  request(`/items/${itemId}/watch`, { method: 'POST' })

export const addLink = (itemId, target_id, link_type = 'relates_to') =>
  request(`/items/${itemId}/links`, {
    method: 'POST',
    body: JSON.stringify({ target_id, link_type }),
  })
export const deleteLink = (linkId) =>
  request(`/links/${linkId}`, { method: 'DELETE' })

// Approvals
export const listApprovals = (status = '') =>
  request(`/approvals${qs({ status })}`)

// Live EXIR Records
export const listExirRecords = (category = '', q = '') =>
  request(`/exir-records${qs({ category, q })}`)
export const quickCreateFromRecord = (entity_type, entity_id, overrides = {}) =>
  request('/quick-create-from-record', {
    method: 'POST',
    body: JSON.stringify({ entity_type, entity_id, ...overrides }),
  })

// Recurring Templates
export const listRecurring = () => request('/recurring')
export const createRecurring = (payload) =>
  request('/recurring', { method: 'POST', body: JSON.stringify(payload) })
export const updateRecurring = (templateId, payload) =>
  request(`/recurring/${templateId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
export const runRecurring = (templateId) =>
  request(`/recurring/${templateId}/run`, { method: 'POST' })

// Dashboard & Notifications
export const getDashboard = (department_id = '') =>
  request(`/dashboard${qs({ department_id })}`)
export const listNotifications = () => request('/notifications')
export const markNotificationRead = (notifId) =>
  request(`/notifications/${notifId}/read`, { method: 'POST' })
export const markAllNotificationsRead = () =>
  request('/notifications/read-all', { method: 'POST' })

// AI Assistant
export const aiChat = (prompt) =>
  request('/ai/chat', { method: 'POST', body: JSON.stringify({ prompt }) })
