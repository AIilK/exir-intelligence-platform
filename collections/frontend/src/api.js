const BASE = '/api/collections'

export class ApiError extends Error {
  constructor(status, message) {
    super(message)
    this.status = status
  }
}

async function request(path, { method = 'GET', body } = {}) {
  const opts = {
    method,
    credentials: 'include',
    headers: { Accept: 'application/json' },
  }
  if (body !== undefined) {
    opts.headers['Content-Type'] = 'application/json'
    opts.body = JSON.stringify(body)
  }
  const res = await fetch(`${BASE}${path}`, opts)
  const text = await res.text()
  let data = null
  try {
    data = text ? JSON.parse(text) : {}
  } catch {
    data = { detail: text }
  }
  if (!res.ok) {
    throw new ApiError(res.status, data?.detail || data?.message || `خطای ${res.status}`)
  }
  return data
}

export const api = {
  me: () => request('/auth/me'),
  login: (username, password) => request('/auth/login', { method: 'POST', body: { username, password } }),
  logout: () => request('/auth/logout', { method: 'POST' }),

  assignees: () => request('/users/assignees'),
  listUsers: () => request('/users'),
  listExirUsers: () => request('/users/exir'),
  importExirUser: (payload) => request('/users/import-exir', { method: 'POST', body: payload }),
  createUser: (payload) => request('/users', { method: 'POST', body: payload }),
  updateUser: (userId, payload) => request(`/users/${userId}`, { method: 'PATCH', body: payload }),

  receivablesSummary: (refresh = false) => request(`/receivables/summary${refresh ? '?refresh=true' : ''}`),
  karamadAll: (params = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '' && v !== false) qs.set(k, String(v))
    })
    const q = qs.toString()
    return request(`/receivables/karamad/all${q ? `?${q}` : ''}`)
  },
  karamadBranch: (branchId, params = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '' && v !== false) qs.set(k, String(v))
    })
    const q = qs.toString()
    return request(`/receivables/karamad/${branchId}${q ? `?${q}` : ''}`)
  },
  rahkaranCustomers: (params = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '' && v !== false) qs.set(k, String(v))
    })
    const q = qs.toString()
    return request(`/receivables/rahkaran${q ? `?${q}` : ''}`)
  },

  listCases: (params = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    })
    const q = qs.toString()
    return request(`/cases${q ? `?${q}` : ''}`)
  },
  openCase: (payload) => request('/cases/open', { method: 'POST', body: payload }),
  getCase: (caseId) => request(`/cases/${caseId}`),
  caseFinancialDetail: (caseId) => request(`/cases/${caseId}/financial-detail`),
  patchCase: (caseId, payload) => request(`/cases/${caseId}`, { method: 'PATCH', body: payload }),
  deleteCase: (caseId, reason) =>
    request(`/cases/${caseId}`, { method: 'DELETE', body: reason ? { reason } : undefined }),
  restoreCase: (caseId) => request(`/cases/${caseId}/restore`, { method: 'POST' }),
  createAction: (caseId, payload) => request(`/cases/${caseId}/actions`, { method: 'POST', body: payload }),
  editAction: (actionId, payload) => request(`/actions/${actionId}`, { method: 'PATCH', body: payload }),
  deleteAction: (actionId, reason) =>
    request(`/actions/${actionId}`, { method: 'DELETE', body: reason ? { reason } : undefined }),
  restoreAction: (actionId) => request(`/actions/${actionId}/restore`, { method: 'POST' }),
  adminAuditHistory: (limit = 200) => request(`/admin/audit-history?limit=${limit}`),
  financeReview: (caseId, payload) =>
    request(`/cases/${caseId}/finance-review`, { method: 'POST', body: payload }),

  patchPromise: (promiseId, payload) => request(`/promises/${promiseId}`, { method: 'PATCH', body: payload }),
  patchTask: (taskId, payload) => request(`/tasks/${taskId}`, { method: 'PATCH', body: payload }),

  worklist: (tab = 'overdue', onlyMine = false) =>
    request(`/worklist?tab=${encodeURIComponent(tab)}&only_mine=${onlyMine ? 'true' : 'false'}`),

  outcomes: (includeInactive = false) =>
    request(`/outcomes?include_inactive=${includeInactive ? 'true' : 'false'}`),
  createOutcome: (payload) => request('/outcomes', { method: 'POST', body: payload }),
  patchOutcome: (code, payload) => request(`/outcomes/${encodeURIComponent(code)}`, { method: 'PATCH', body: payload }),

  reports: () => request('/reports'),
  reportByDate: (date) => {
    const qs = new URLSearchParams()
    if (date) qs.set('date', date)
    const q = qs.toString()
    return request(`/reports/by-date${q ? `?${q}` : ''}`)
  },
  reportByOfficer: (params = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    })
    const q = qs.toString()
    return request(`/reports/by-officer${q ? `?${q}` : ''}`)
  },
  reportByCustomer: (params = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    })
    const q = qs.toString()
    return request(`/reports/by-customer${q ? `?${q}` : ''}`)
  },
  receivablesExportUrl: (params = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '' && v !== false) qs.set(k, String(v))
    })
    return `${BASE}/receivables/export?${qs.toString()}`
  },
  monthlyExportUrl: (params = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '' && v !== false) qs.set(k, String(v))
    })
    return `${BASE}/receivables/export/monthly?${qs.toString()}`
  },
  reportExportUrl: (params = {}) => {
    const qs = new URLSearchParams()
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') qs.set(k, String(v))
    })
    return `${BASE}/reports/export?${qs.toString()}`
  },
}
