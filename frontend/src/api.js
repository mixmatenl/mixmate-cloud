const BASE = import.meta.env.VITE_API_URL || ''

function getToken() {
  return localStorage.getItem('mm_token')
}

export async function fetchApi(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) }
  const token = getToken()
  if (token) headers['Authorization'] = `Bearer ${token}`
  const res = await fetch(BASE + path, { ...options, headers })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Onbekende fout' }))
    throw new Error(err.detail || 'Fout')
  }
  return res.json()
}

async function req(method, path, body) {
  const headers = { 'Content-Type': 'application/json' }
  const token = getToken()
  if (token) headers['Authorization'] = `Bearer ${token}`
  const res = await fetch(BASE + path, {
    method,
    headers,
    body: body ? JSON.stringify(body) : undefined,
  })
  if (!res.ok) {
    const err = await res.json().catch(() => ({ detail: 'Onbekende fout' }))
    const error = new Error(err.detail || 'Fout')
    error.status = res.status
    throw error
  }
  return res.json()
}

export const api = {
  // Auth
  login:          (email, password)              => req('POST', '/api/auth/login',           { email, password }),
  register:       (name, email, password)        => req('POST', '/api/auth/register',        { name, email, password }),
  verifyEmail:     (email, code)                    => req('POST', '/api/auth/verify-email',        { email, code }),
  twofaSetup:      (setup_token)                    => req('POST', '/api/auth/2fa/setup',     { setup_token }),
  twofaEnable:     (enroll_token, code)             => req('POST', '/api/auth/2fa/enable',    { enroll_token, code }),
  twofaUseEmail:   (setup_token)                    => req('POST', '/api/auth/2fa/use-email', { setup_token }),
  twofaVerify:     (challenge, code)                => req('POST', '/api/auth/2fa/verify',    { challenge, code }),
  twofaResend:     (challenge)                      => req('POST', '/api/auth/2fa/resend',    { challenge }),
  twofaStatus:     ()                               => req('GET',  '/api/account/2fa'),
  twofaBegin:      (password, code)                 => req('POST', '/api/account/2fa/begin',  { password, code }),
  resendVerification: (email)                       => req('POST', '/api/auth/resend-verification', { email }),
  changePassword:  (current_password, new_password) => req('POST', '/api/auth/change-password',  { current_password, new_password }),
  forgotPassword:  (email)                          => req('POST', '/api/auth/forgot-password',  { email }),
  resetPassword:   (email, code, password)          => req('POST', '/api/auth/reset-password',   { email, code, password }),

  // Machines
  getMachines:   ()              => req('GET',    '/api/machines'),
  pairMachine:   (code)          => req('POST',   '/api/machines/pair', { code }),
  unpairMachine: (machine_id)    => req('DELETE', `/api/machines/${machine_id}`),
  renameMachine:      (machine_id, name)          => req('PATCH', `/api/machines/${machine_id}`, { name }),
  updateMachine:      (machine_id, body)          => req('PATCH', `/api/machines/${machine_id}`, body),
  patch:              (path, body)                => req('PATCH', path, body),
  machineStatus: (machine_id)    => req('GET',    `/api/machines/${machine_id}/status`),

  // Machine data (doorgestuurd naar Pi)
  getRecipes:       (mid)           => req('GET',    `/api/machines/${mid}/recipes`),
  createRecipe:     (mid, data)     => req('POST',   `/api/machines/${mid}/recipes`, data),
  updateRecipe:     (mid, id, data) => req('PATCH',  `/api/machines/${mid}/recipes/${id}`, data),
  deleteRecipe:     (mid, id)       => req('DELETE', `/api/machines/${mid}/recipes/${id}`),

  getIngredients:        (mid)           => req('GET',    `/api/machines/${mid}/ingredients`),
  createIngredient:      (mid, data)     => req('POST',   `/api/machines/${mid}/ingredients`, data),
  updateIngredient:      (mid, id, data) => req('PATCH',  `/api/machines/${mid}/ingredients/${id}`, data),
  deleteIngredient:      (mid, id)       => req('DELETE', `/api/machines/${mid}/ingredients/${id}`),
  uploadIngredientImage: async (mid, id, file) => {
    const token = localStorage.getItem('mm_token')
    const form  = new FormData(); form.append('file', file)
    const res   = await fetch(`${BASE}/api/machines/${mid}/ingredients/${id}/image`, {
      method: 'POST', headers: token ? { Authorization: `Bearer ${token}` } : {}, body: form,
    })
    if (!res.ok) { const e = await res.json().catch(() => ({})); throw new Error(e.detail || 'Upload mislukt') }
    return res.json()
  },

  getIngredientCategories:    (mid)           => req('GET',    `/api/machines/${mid}/ingredient-categories`),
  createIngredientCategory:   (mid, data)     => req('POST',   `/api/machines/${mid}/ingredient-categories`, data),
  updateIngredientCategory:   (mid, id, data) => req('PATCH',  `/api/machines/${mid}/ingredient-categories/${id}`, data),
  deleteIngredientCategory:   (mid, id)       => req('DELETE', `/api/machines/${mid}/ingredient-categories/${id}`),

  getBartenderPin:  (mid)           => req('GET',    `/api/machines/${mid}/bartender-pin`),
  setBartenderPin:  (mid, new_pin)  => req('POST',   `/api/machines/${mid}/bartender-pin`, { admin_pin: '0502', new_pin }),

  getGlasses:       (mid)           => req('GET',    `/api/machines/${mid}/glasses`),
  createGlass:      (mid, data)     => req('POST',   `/api/machines/${mid}/glasses`, data),
  updateGlass:      (mid, id, data) => req('PATCH',  `/api/machines/${mid}/glasses/${id}`, data),
  deleteGlass:      (mid, id)       => req('DELETE', `/api/machines/${mid}/glasses/${id}`),

  getCategories:    (mid)           => req('GET',    `/api/machines/${mid}/categories`),
  createCategory:   (mid, data)     => req('POST',   `/api/machines/${mid}/categories`, data),
  updateCategory:   (mid, id, data) => req('PATCH',  `/api/machines/${mid}/categories/${id}`, data),
  deleteCategory:   (mid, id)       => req('DELETE', `/api/machines/${mid}/categories/${id}`),

  getPumps:         (mid)           => req('GET',    `/api/machines/${mid}/pumps`),
  updatePump:       (mid, id, data) => req('PATCH',  `/api/machines/${mid}/pumps/${id}`, data),

  getSettings:      (mid)           => req('GET',    `/api/machines/${mid}/settings`),
  updateSettings:   (mid, data)     => req('POST',   `/api/machines/${mid}/settings`, data),

  getMachineInfo:   (mid)           => req('GET',    `/api/machines/${mid}/info`),

  // Support
  submitSupport:  (data)               => req('POST',  '/api/support',                  data),
  getTickets:     ()                   => req('GET',   '/api/support/tickets'),
  updateTicket:   (id, data)           => req('PATCH', `/api/support/tickets/${id}`,    data),

  // Update
  triggerUpdate: (machine_id) => req('POST', `/api/machines/${machine_id}/trigger-update`),

  // Spoelroutine
  flushMachine:    (mid, pumps) => req('POST', `/api/machines/${mid}/flush`, { pumps }),
  getFlushStatus:  (mid)        => req('GET',  `/api/machines/${mid}/flush-status`),
  getFlushLog:      (mid)        => req('GET',   `/api/machines/${mid}/flush-log`),
  getFlushSchedule: (mid)        => req('GET',   `/api/machines/${mid}/flush-schedule`),
  updateFlushSchedule: (mid, data) => req('PATCH', `/api/machines/${mid}/flush-schedule`, data),
  getCooldownStatus: (mid)       => req('GET',  `/api/machines/${mid}/cooldown-status`),
  getBlockStatus:  (mid)        => req('GET',  `/api/machines/${mid}/block-status`),
  blockMachine:    (mid)        => req('POST', `/api/machines/${mid}/block`),
  unblockMachine:  (mid)        => req('POST', `/api/machines/${mid}/unblock`),

  // Team
  getMembers:    (mid)              => req('GET',    `/api/machines/${mid}/members`),
  addMember:     (mid, email, role) => req('POST',   `/api/machines/${mid}/members`, { email, role }),
  updateMember:  (mid, id, role)    => req('PATCH',  `/api/machines/${mid}/members/${id}`, { role }),
  removeMember:  (mid, id)          => req('DELETE', `/api/machines/${mid}/members/${id}`),

  // Receptvergrendeling
  getLocks:      (mid)       => req('GET',    `/api/machines/${mid}/locks`),
  lockRecipe:    (mid, rid)  => req('POST',   `/api/machines/${mid}/recipes/${rid}/lock`),
  unlockRecipe:  (mid, rid)  => req('DELETE', `/api/machines/${mid}/recipes/${rid}/lock`),

  // Rapporten
  getMachinePours:     (mid, date) => req('GET', `/api/machines/${mid}/pours${date ? `?date=${date}` : ''}`),
  getMachinePourStats: (mid)       => req('GET', `/api/machines/${mid}/pour-stats`),

  // Financieel (alleen vennoten)
  financeAccess:  ()        => req('GET',    '/api/finance/access'),
  financeOverview: (qs)     => req('GET',    `/api/finance/overview${qs ? `?${qs}` : ''}`),
  financeCreate:  (d)       => req('POST',   '/api/finance/entries', d),
  financeUpdate:  (id, d)   => req('PATCH',  `/api/finance/entries/${id}`, d),
  financeDelete:  (id)      => req('DELETE', `/api/finance/entries/${id}`),
  financeVatReturn: (year, kind, n) => req('GET', `/api/finance/vat-return?year=${year}&kind=${kind}&n=${n}`),
  academy:        ()                               => req('GET',  '/api/academy'),
  academyQuiz:    (moduleId, answers)              => req('POST', `/api/academy/${moduleId}/quiz`, { answers }),
  academyAccess:  ()                               => req('GET',  '/api/academy/access'),
  academyAdd:     (name, email)                    => req('POST', '/api/academy/employees', { name, email }),
  academyRemove:  (id)                             => req('DELETE', `/api/academy/employees/${id}`),
  acceptInvite:   (token, password)                => req('POST', '/api/auth/accept-invite', { token, password }),
  myDocuments:    ()                               => req('GET',  '/api/academy/documents'),
  teamDocuments:  (personId)                       => req('GET',  `/api/academy/team/${personId}/documents`),
  signDocument:   (id, data)                       => req('POST', `/api/academy/documents/${id}/sign`, data),
  fillDetails:    (id, data)                       => req('POST', `/api/academy/documents/${id}/details`, data),
  startSigning:   (id)                             => req('POST', `/api/academy/documents/${id}/start`, {}),
  previewContract: async (personId, data) => {
    const res = await fetch(`${BASE}/api/academy/team/${personId}/contract`, { method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${localStorage.getItem('mm_token')}` }, body: JSON.stringify({ ...data, preview: true }) })
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || 'Voorbeeld maken is niet gelukt')
    return res.blob()
  },
  sendContract:   (personId, data)                 => req('POST', `/api/academy/team/${personId}/contract`, data),
  documentProof:  (id)                             => req('GET',  `/api/academy/documents/${id}/proof`),
  deleteDocument: (id)                             => req('DELETE', `/api/academy/documents/${id}`),
  documentFile:   async (id) => {
    const res = await fetch(`${BASE}/api/academy/documents/${id}/file`, { headers: { Authorization: `Bearer ${localStorage.getItem('mm_token')}` } })
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || 'Openen is niet gelukt')
    return res.blob()
  },
  uploadDocument: async (personId, file, title, sign) => {
    const form = new FormData(); form.append('file', file)
    const res = await fetch(`${BASE}/api/academy/team/${personId}/documents?title=${encodeURIComponent(title)}&sign=${sign}`,
      { method: 'POST', headers: { Authorization: `Bearer ${localStorage.getItem('mm_token')}` }, body: form })
    const data = await res.json().catch(() => ({}))
    if (!res.ok) throw new Error(data.detail || 'Uploaden is niet gelukt')
    return data
  },
  academyInvite:  (customer_id)                    => req('POST', '/api/academy/invite', { customer_id }),
  academyTeam:    ()                               => req('GET',  '/api/academy/team'),
  academySignoff: (customer_id, module_id, signed) => req('POST', '/api/academy/signoff', { customer_id, module_id, signed }),
  financeSaveVatDraft: (period_key, data) => req('PUT', '/api/finance/vat-return/draft', { period_key, data }),
  financeVatPayout: (entry_ids, paid_at) => req('POST', '/api/finance/vat-payout', { entry_ids, paid_at }),
  financeRemoveAttachment: (id) => req('DELETE', `/api/finance/entries/${id}/attachment`),
  financeUpload: async (id, file) => {
    const token = localStorage.getItem('mm_token')
    const form  = new FormData(); form.append('file', file)
    const res   = await fetch(`${BASE}/api/finance/entries/${id}/attachment`, {
      method: 'POST', headers: token ? { Authorization: `Bearer ${token}` } : {}, body: form,
    })
    if (!res.ok) { const e = await res.json().catch(() => ({})); throw new Error(e.detail || 'Upload mislukt') }
    return res.json()
  },
  financeBlob: async (path) => {
    const token = localStorage.getItem('mm_token')
    const res   = await fetch(`${BASE}${path}`, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
    if (!res.ok) { const e = await res.json().catch(() => ({})); throw new Error(e.detail || 'Downloaden mislukt') }
    return res.blob()
  },

  // Backup (recepten/ingrediënten/glazen/categorieën)
  createBackup:  (mid)              => req('POST',   `/api/machines/${mid}/backup`),
  listBackups:   ()                 => req('GET',    '/api/backups'),
  deleteBackup:  (backupId)         => req('DELETE',  `/api/backups/${backupId}`),
  restoreBackup: (mid, backupId)    => req('POST',    `/api/machines/${mid}/restore`, { backup_id: backupId }),

  // Admin
  adminMe:              ()              => req('GET',   '/api/admin/me'),
  adminSearchCustomers: (q)             => req('GET',   `/api/admin/customers?q=${encodeURIComponent(q || '')}`),
  adminRestartMachine:  (machine_id)    => req('POST',  `/api/admin/machines/${machine_id}/restart`),
  adminRaw:             (method, path, body) => req(method, path, body),
  adminUpdateCustomer:  (id, data)      => req('PATCH',  `/api/admin/customers/${id}`, data),
  adminDeleteCustomer:  (id)            => req('DELETE', `/api/admin/customers/${id}`),
  adminResetPassword:   (id)            => req('POST',   `/api/admin/customers/${id}/reset-password`),
  adminGetDemoStatus:   (mid)           => req('GET',    `/api/admin/machines/${mid}/demo-status`),
  adminActivateDemo:    (mid)           => req('POST',   `/api/admin/machines/${mid}/demo/activate`),
  adminDeactivateDemo:  (mid)           => req('POST',   `/api/admin/machines/${mid}/demo/deactivate`),
  adminGetTickets:      ()              => req('GET',    '/api/admin/tickets'),
  adminUpdateTicket:    (id, data)      => req('PATCH',  `/api/admin/tickets/${id}`, data),
  adminDeleteTicket:    (id)            => req('DELETE', `/api/admin/tickets/${id}`),
  adminAddResponse:     (id, message)   => req('POST',   `/api/admin/tickets/${id}/responses`, { message }),
  adminGetResponses:    (id)            => req('GET',    `/api/support/tickets/${id}/responses`),
  resolveTicket:        (id)            => req('PATCH',  `/api/support/tickets/${id}/resolve`),
  setPassword:          (new_password)  => req('POST',   '/api/auth/set-password', { new_password }),
  accountMe:            ()              => req('GET',    '/api/account/me'),
  toggleNewsletter:     (subscribed)    => req('PATCH',  '/api/account/newsletter', { subscribed }),
  updateProfile:        (data)          => req('PATCH',  '/api/account/profile', data),
  adminNewsletterSubscribers: ()        => req('GET',    '/api/admin/newsletter/subscribers'),
  adminNewsletterSend:  (subject, content) => req('POST', '/api/admin/newsletter/send', { subject, content }),

  // Demo sync
  getDemoStatus:     (mid) => req('GET',  `/api/machines/${mid}/demo-status`),
  exitDemoSlideshow: (mid) => req('POST', `/api/machines/${mid}/demo/exit-slideshow`),
  activateDemo:      (mid) => req('POST', `/api/machines/${mid}/demo/activate`),
  deactivateDemo:    (mid) => req('POST', `/api/machines/${mid}/demo/deactivate`),

  // Webshop – instellingen
  getShopSettings:  ()       => req('GET',   '/api/shop/settings'),
  saveShopSettings: (data)   => req('POST',  '/api/shop/settings', data),

  // Webshop – series
  getShopSeries:     ()           => req('GET',    '/api/shop/series'),
  getShopSeriesPublic: ()         => fetch((import.meta.env.VITE_API_URL || '') + '/api/shop/series/public').then(r => r.json()),
  createShopSeries:  (data)       => req('POST',   '/api/shop/series', data),
  updateShopSeries:  (id, data)   => req('PATCH',  `/api/shop/series/${id}`, data),
  deleteShopSeries:  (id)         => req('DELETE', `/api/shop/series/${id}`),

  // Webshop – producten (admin)
  getShopProducts:      ()           => req('GET',    '/api/shop/products'),
  faireImport:          (url)        => req('POST',   '/api/shop/faire-import', { url }),
  aiDescription:        (data)       => req('POST',   '/api/shop/ai-description', data),
  createShopProduct:    (data)       => req('POST',   '/api/shop/products', data),
  updateShopProduct:    (id, data)   => req('PATCH',  `/api/shop/products/${id}`, data),
  deleteShopProduct:    (id)         => req('DELETE', `/api/shop/products/${id}`),

  // Webshop – producten (publiek, geen auth)
  getShopProductsPublic: () => fetch((import.meta.env.VITE_API_URL || '') + '/api/shop/products/public').then(r => r.json()),

  // Webshop – bestellingen
  getShopOrders:        ()           => req('GET',   '/api/shop/orders'),
  getShopOrder:         (id)         => req('GET',   `/api/shop/orders/${id}`),
  updateOrderStatus:    (id, status) => req('PATCH', `/api/shop/orders/${id}/status`, { status }),
  updatePaymentStatus:  (id, ps)     => req('PATCH', `/api/shop/orders/${id}/payment`, { payment_status: ps }),
  deleteOrder:          (id)         => req('DELETE', `/api/shop/orders/${id}`),
  sendInvoice:          (id)         => req('POST',  `/api/shop/orders/${id}/invoice`),
  getInvoiceHtml:       (id)         => req('GET',   `/api/shop/orders/${id}/invoice`),
  setRefund:            (id, amount, reason) => req('POST', `/api/shop/orders/${id}/refund`, { refund_amount: amount, refund_reason: reason }),
  getShopReport:        (year, month) => req('GET',  `/api/shop/report?year=${year}&month=${month}`),
  getMyOrders:          ()           => req('GET',   '/api/shop/my-orders'),

  // Webshop – bestellen (auth vereist)
  placeShopOrder: (data) => req('POST', '/api/shop/orders', data),

  // App downloads (admin)
  getApps: () => req('GET', '/api/admin/apps'),
  getAppDownloadUrl: (filename) => `${BASE}/api/admin/apps/${filename}?token=${encodeURIComponent(getToken())}`,

  // Nieuwsbrief historie
  adminNewsletterHistory: () => req('GET', '/api/admin/newsletter/history'),

  // HR taken beheer
  hrTasksOverview:   ()           => req('GET',    '/api/hr/tasks/overview'),
  hrCreateTask:      (body)       => req('POST',   '/api/hr/tasks/create', body),
  hrDeleteTask:      (id)         => req('DELETE', `/api/hr/tasks/${id}`),
  hrDeleteTaskByKey: (key)        => req('DELETE', `/api/hr/tasks/key/${key}`),
}
