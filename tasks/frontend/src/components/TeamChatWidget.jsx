import React, { useState, useEffect, useRef, useCallback } from 'react'
import {
  MessageSquare,
  X,
  Search,
  Send,
  Mic,
  Square,
  Image as ImageIcon,
  Paperclip,
  ArrowRight,
  Download,
  FileText,
  Trash2,
} from 'lucide-react'
import {
  listChatContacts,
  listChatMessages,
  sendChatMessage,
  getChatFileUrl,
  getChatUnreadCount,
} from '../api'
import { toPersianDigits, formatJalali } from '../jalali'
import ImagePreviewModal from './ImagePreviewModal'

const ROLE_LABELS = {
  admin: 'مدیر سیستم',
  executive: 'مدیر ارشد',
  dept_manager: 'مدیر دپارتمان',
  member: 'کارشناس',
  viewer: 'مشاهده‌گر',
}

function formatFileSize(bytes) {
  if (!bytes || bytes <= 0) return ''
  if (bytes < 1024) return `${toPersianDigits(bytes)} بایت`
  if (bytes < 1024 * 1024)
    return `${toPersianDigits((bytes / 1024).toFixed(1))} کیلوبایت`
  return `${toPersianDigits((bytes / (1024 * 1024)).toFixed(1))} مگابایت`
}

function formatTimer(sec) {
  const m = String(Math.floor(sec / 60)).padStart(2, '0')
  const s = String(sec % 60).padStart(2, '0')
  return toPersianDigits(`${m}:${s}`)
}

function formatMsgTime(isoStr) {
  if (!isoStr) return ''
  try {
    const d = new Date(isoStr)
    if (Number.isNaN(d.getTime())) return formatJalali(isoStr)
    const hh = String(d.getHours()).padStart(2, '0')
    const mm = String(d.getMinutes()).padStart(2, '0')
    return toPersianDigits(`${hh}:${mm}`)
  } catch {
    return ''
  }
}

export default function TeamChatWidget({ currentUser, departments = [], onToast }) {
  const [open, setOpen] = useState(false)
  const [unreadTotal, setUnreadTotal] = useState(0)
  const [contacts, setContacts] = useState([])
  const [contactSearch, setContactSearch] = useState('')
  const [selectedPeer, setSelectedPeer] = useState(null)
  const [messages, setMessages] = useState([])
  const [loadingMsgs, setLoadingMsgs] = useState(false)

  const [text, setText] = useState('')
  const [sending, setSending] = useState(false)
  const [previewImage, setPreviewImage] = useState(null)

  // Voice recording state
  const [recording, setRecording] = useState(false)
  const [recordSeconds, setRecordSeconds] = useState(0)
  const mediaRecorderRef = useRef(null)
  const audioChunksRef = useRef([])
  const streamRef = useRef(null)
  const recordTimerRef = useRef(null)
  const cancelRecordRef = useRef(false)

  const imageInputRef = useRef(null)
  const fileInputRef = useRef(null)
  const messagesEndRef = useRef(null)

  const deptNameById = useCallback(
    (deptId) => {
      const d = departments.find((x) => Number(x.id) === Number(deptId))
      return d ? d.name_fa : ''
    },
    [departments],
  )

  const fetchUnread = useCallback(async () => {
    try {
      const res = await getChatUnreadCount()
      const count =
        typeof res === 'number'
          ? res
          : Number(res?.unread_count ?? res?.count ?? 0)
      setUnreadTotal(count)
    } catch {
      // ignore background poll errors
    }
  }, [])

  const fetchContacts = useCallback(async () => {
    try {
      const res = await listChatContacts()
      const list = Array.isArray(res) ? res : res?.contacts || []
      setContacts(list)
      const sum = list.reduce((acc, c) => acc + Number(c.unread_count || 0), 0)
      setUnreadTotal(sum)
    } catch {
      // ignore
    }
  }, [])

  const fetchMessages = useCallback(
    async (peerId, silent = false) => {
      if (!peerId) return
      if (!silent) setLoadingMsgs(true)
      try {
        const res = await listChatMessages(peerId)
        const list = Array.isArray(res) ? res : res?.messages || []
        setMessages(list)
      } catch (err) {
        if (!silent) onToast?.(err.message || 'خطا در دریافت پیام‌ها', 'error')
      } finally {
        if (!silent) setLoadingMsgs(false)
      }
    },
    [onToast],
  )

  // Poll unread count when closed
  useEffect(() => {
    fetchUnread()
    const id = setInterval(fetchUnread, 10000)
    return () => clearInterval(id)
  }, [fetchUnread])

  // Poll contacts & active thread every 5s when open
  useEffect(() => {
    if (!open) return
    fetchContacts()
    if (selectedPeer) {
      fetchMessages(selectedPeer.id, false)
    }
    const id = setInterval(() => {
      fetchContacts()
      if (selectedPeer) {
        fetchMessages(selectedPeer.id, true)
      }
    }, 5000)
    return () => clearInterval(id)
  }, [open, selectedPeer, fetchContacts, fetchMessages])

  // Scroll to newest message
  useEffect(() => {
    if (open && selectedPeer) {
      messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' })
    }
  }, [messages.length, open, selectedPeer])

  // Close chat popover on Escape (unless image preview lightbox is open)
  useEffect(() => {
    if (!open || previewImage) return
    function onKeyDown(e) {
      if (e.key === 'Escape') {
        setOpen(false)
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [open, previewImage])

  // Cleanup recorder on unmount
  useEffect(() => {
    return () => {
      if (recordTimerRef.current) clearInterval(recordTimerRef.current)
      if (streamRef.current) {
        streamRef.current.getTracks().forEach((t) => t.stop())
      }
    }
  }, [])

  async function handleSendText(e) {
    e?.preventDefault()
    if (!selectedPeer || !text.trim() || sending) return
    setSending(true)
    try {
      await sendChatMessage({
        recipient_id: selectedPeer.id,
        msg_type: 'text',
        body: text.trim(),
      })
      setText('')
      await fetchMessages(selectedPeer.id, true)
      fetchContacts()
    } catch (err) {
      onToast?.(err.message || 'ارسال پیام ناموفق بود', 'error')
    } finally {
      setSending(false)
    }
  }

  async function handleFileSelect(e, msgType) {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file || !selectedPeer) return
    setSending(true)
    try {
      await sendChatMessage({
        recipient_id: selectedPeer.id,
        msg_type: msgType,
        body: msgType === 'image' ? 'تصویر' : file.name,
        file,
      })
      await fetchMessages(selectedPeer.id, true)
      fetchContacts()
    } catch (err) {
      onToast?.(err.message || 'بارگذاری فایل ناموفق بود', 'error')
    } finally {
      setSending(false)
    }
  }

  async function startRecording() {
    if (!selectedPeer) return
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      onToast?.('مرورگر شما از ضبط صدای مستقیم پشتیبانی نمی‌کند.', 'error')
      return
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      streamRef.current = stream
      const mimeType = MediaRecorder.isTypeSupported('audio/webm')
        ? 'audio/webm'
        : ''
      const recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream)
      audioChunksRef.current = []
      cancelRecordRef.current = false

      recorder.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) {
          audioChunksRef.current.push(ev.data)
        }
      }

      recorder.onstop = async () => {
        if (recordTimerRef.current) clearInterval(recordTimerRef.current)
        stream.getTracks().forEach((t) => t.stop())
        streamRef.current = null
        setRecording(false)
        setRecordSeconds(0)

        if (cancelRecordRef.current || audioChunksRef.current.length === 0) return

        const blob = new Blob(audioChunksRef.current, {
          type: recorder.mimeType || 'audio/webm',
        })
        const ext = (recorder.mimeType || '').includes('ogg') ? 'ogg' : 'webm'
        const voiceFile = new File([blob], `voice-${Date.now()}.${ext}`, {
          type: blob.type,
        })
        setSending(true)
        try {
          await sendChatMessage({
            recipient_id: selectedPeer.id,
            msg_type: 'voice',
            body: 'پیام صوتی',
            file: voiceFile,
          })
          await fetchMessages(selectedPeer.id, true)
          fetchContacts()
        } catch (err) {
          onToast?.(err.message || 'ارسال پیام صوتی ناموفق بود', 'error')
        } finally {
          setSending(false)
        }
      }

      mediaRecorderRef.current = recorder
      recorder.start()
      setRecording(true)
      setRecordSeconds(0)
      recordTimerRef.current = setInterval(() => {
        setRecordSeconds((s) => s + 1)
      }, 1000)
    } catch {
      onToast?.('دسترسی به میکروفون تایید نشد.', 'error')
    }
  }

  function stopRecording(cancel = false) {
    cancelRecordRef.current = cancel
    if (mediaRecorderRef.current && mediaRecorderRef.current.state !== 'inactive') {
      mediaRecorderRef.current.stop()
    }
  }

  const filteredContacts = contacts.filter((c) => {
    if (Number(c.id) === Number(currentUser?.id)) return false
    if (!contactSearch.trim()) return true
    const q = contactSearch.trim().toLowerCase()
    const deptLabel = deptNameById(c.department_id).toLowerCase()
    return (
      (c.full_name || '').toLowerCase().includes(q) ||
      (c.username || '').toLowerCase().includes(q) ||
      deptLabel.includes(q)
    )
  })

  return (
    <>
      {/* Floating Chat Button (bottom-left, z-40) */}
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        className="fixed bottom-5 left-5 z-40 flex items-center gap-2 rounded-full bg-[var(--accent)] text-[var(--accent-ink)] px-4 py-2.5 shadow-[var(--shadow-md)] hover:bg-[var(--accent-hover)] transition-colors text-xs font-semibold"
        title="گفتگوی داخلی تیم"
        aria-label="گفتگوی داخلی تیم"
      >
        {open ? (
          <X className="w-4 h-4" />
        ) : (
          <MessageSquare className="w-4 h-4" />
        )}
        <span>گفتگوی تیم</span>
        {unreadTotal > 0 && (
          <span className="min-w-[18px] h-[18px] px-1 rounded-full bg-[var(--danger)] text-white text-[10px] font-bold flex items-center justify-center tabular-nums">
            {toPersianDigits(unreadTotal > 99 ? '99+' : unreadTotal)}
          </span>
        )}
      </button>

      {/* Sleek RTL Popup (~380x520) */}
      {open && (
        <div
          dir="rtl"
          className="ops-chat-popover fixed bottom-20 left-5 z-40 w-[380px] max-w-[calc(100vw-2rem)] h-[520px] max-h-[calc(100vh-6rem)] rounded-2xl border border-[var(--border-hairline)] bg-[var(--bg-surface)] shadow-[var(--shadow-md)] flex flex-col overflow-hidden"
        >
          {/* Header */}
          <div className="px-4 py-3 border-b border-[var(--border-hairline)] bg-[var(--bg-subtle)]/50 flex items-center justify-between gap-2">
            {selectedPeer ? (
              <div className="flex items-center gap-2.5 min-w-0">
                <button
                  type="button"
                  onClick={() => {
                    if (recording) stopRecording(true)
                    setSelectedPeer(null)
                    fetchContacts()
                  }}
                  className="ops-btn ops-btn-ghost !p-1"
                  title="بازگشت به مخاطبین"
                >
                  <ArrowRight className="w-4 h-4" />
                </button>
                <div
                  className="w-8 h-8 rounded-full text-white text-xs font-bold flex items-center justify-center shrink-0"
                  style={{ backgroundColor: selectedPeer.avatar_color || '#0D6E6E' }}
                >
                  {(selectedPeer.full_name || selectedPeer.username || 'ک').slice(0, 1)}
                </div>
                <div className="min-w-0">
                  <div className="text-xs font-bold text-[var(--text-ink)] truncate">
                    {selectedPeer.full_name || selectedPeer.username}
                  </div>
                  <div className="text-[10px] text-[var(--text-soft)] truncate">
                    {deptNameById(selectedPeer.department_id) ||
                      ROLE_LABELS[selectedPeer.role] ||
                      ''}
                  </div>
                </div>
              </div>
            ) : (
              <div className="flex items-center gap-2">
                <MessageSquare className="w-4 h-4 text-[var(--accent)]" />
                <div>
                  <div className="text-xs font-bold text-[var(--text-ink)]">
                    گفتگوی داخلی تیم
                  </div>
                  <div className="text-[10px] text-[var(--text-soft)]">
                    پیام متنی، صوتی، تصویر و فایل
                  </div>
                </div>
              </div>
            )}

            <button
              type="button"
              onClick={() => setOpen(false)}
              className="ops-btn ops-btn-ghost !p-1"
              aria-label="بستن گفتگو"
            >
              <X className="w-4 h-4" />
            </button>
          </div>

          {/* Body: Contacts List OR Conversation */}
          {!selectedPeer ? (
            <div className="flex-1 flex flex-col min-h-0">
              <div className="p-2.5 border-b border-[var(--border-hairline)]">
                <div className="relative">
                  <Search className="w-3.5 h-3.5 text-[var(--text-soft)] absolute right-3 top-1/2 -translate-y-1/2" />
                  <input
                    type="text"
                    value={contactSearch}
                    onChange={(e) => setContactSearch(e.target.value)}
                    placeholder="جستجوی همکار یا دپارتمان..."
                    className="ops-input !pr-8 !py-1.5 text-xs"
                  />
                </div>
              </div>

              <div className="flex-1 overflow-y-auto divide-y divide-[var(--border-hairline)]">
                {filteredContacts.length === 0 ? (
                  <div className="p-8 text-center text-xs text-[var(--text-soft)]">
                    همکاری یافت نشد.
                  </div>
                ) : (
                  filteredContacts.map((c) => {
                    const deptLabel = deptNameById(c.department_id)
                    const roleLabel = ROLE_LABELS[c.role] || c.role
                    const subtitle = [deptLabel, roleLabel].filter(Boolean).join(' • ')
                    const lastPreview =
                      c.last_message_preview ||
                      c.last_message?.body ||
                      (c.last_message?.msg_type === 'voice'
                        ? 'پیام صوتی'
                        : c.last_message?.msg_type === 'image'
                          ? 'تصویر'
                          : c.last_message?.file_name || '')
                    return (
                      <button
                        key={c.id}
                        type="button"
                        onClick={() => setSelectedPeer(c)}
                        className="w-full text-right px-3.5 py-2.5 hover:bg-[var(--bg-subtle)] transition-colors flex items-center gap-3"
                      >
                        <div
                          className="w-9 h-9 rounded-full text-white text-xs font-bold flex items-center justify-center shrink-0"
                          style={{ backgroundColor: c.avatar_color || '#0D6E6E' }}
                        >
                          {(c.full_name || c.username || 'ک').slice(0, 1)}
                        </div>
                        <div className="flex-1 min-w-0">
                          <div className="flex items-center justify-between gap-2">
                            <span className="text-xs font-bold text-[var(--text-ink)] truncate">
                              {c.full_name || c.username}
                            </span>
                            {Number(c.unread_count) > 0 && (
                              <span className="min-w-[18px] h-[18px] px-1.5 rounded-full bg-[var(--accent)] text-[var(--accent-ink)] text-[10px] font-bold flex items-center justify-center tabular-nums">
                                {toPersianDigits(c.unread_count)}
                              </span>
                            )}
                          </div>
                          {subtitle && (
                            <div className="text-[10px] text-[var(--text-soft)] truncate">
                              {subtitle}
                            </div>
                          )}
                          {lastPreview && (
                            <div className="text-[11px] text-[var(--text-muted)] truncate mt-0.5">
                              {lastPreview}
                            </div>
                          )}
                        </div>
                      </button>
                    )
                  })
                )}
              </div>
            </div>
          ) : (
            <div className="flex-1 flex flex-col min-h-0">
              {/* Message Thread */}
              <div className="flex-1 overflow-y-auto p-3 space-y-2.5 bg-[var(--bg-canvas)]/60">
                {loadingMsgs && messages.length === 0 ? (
                  <div className="py-10 text-center text-xs text-[var(--text-soft)]">
                    در حال بارگذاری گفتگو...
                  </div>
                ) : messages.length === 0 ? (
                  <div className="py-10 text-center text-xs text-[var(--text-soft)]">
                    هنوز پیامی ردوبدل نشده است. اولین پیام را ارسال کنید.
                  </div>
                ) : (
                  messages.map((m) => {
                    const isMine = Number(m.sender_id) === Number(currentUser?.id)
                    const fileUrl =
                      m.stored_name || m.msg_type !== 'text'
                        ? getChatFileUrl(m.id)
                        : null
                    return (
                      <div
                        key={m.id}
                        className={`flex ${isMine ? 'justify-start' : 'justify-end'}`}
                      >
                        <div
                          className={`max-w-[82%] rounded-2xl px-3 py-2 text-xs leading-relaxed ${
                            isMine
                              ? 'bg-[var(--accent)] text-[var(--accent-ink)] rounded-br-sm'
                              : 'bg-[var(--bg-surface)] text-[var(--text-ink)] border border-[var(--border-hairline)] rounded-bl-sm'
                          }`}
                        >
                          {m.msg_type === 'voice' && fileUrl && (
                            <div className="mb-1">
                              <audio
                                controls
                                src={fileUrl}
                                className="h-8 w-52 max-w-full"
                              />
                            </div>
                          )}

                          {m.msg_type === 'image' && fileUrl && (
                            <button
                              type="button"
                              onClick={() =>
                                setPreviewImage({
                                  src: fileUrl,
                                  filename: m.file_name || 'تصویر ارسالی',
                                  sizeBytes: m.size_bytes,
                                })
                              }
                              title="پیش‌نمایش و دانلود تصویر"
                              className="group relative block mb-1.5 text-right focus:outline-none"
                            >
                              <img
                                src={fileUrl}
                                alt={m.file_name || 'تصویر ارسالی'}
                                className="rounded-lg max-h-44 max-w-full object-cover border border-black/10 transition-opacity group-hover:opacity-90"
                              />
                              <span className="absolute bottom-1.5 left-1.5 opacity-0 group-hover:opacity-100 transition-opacity rounded-md bg-black/70 text-white px-2 py-0.5 text-[10px] font-medium">
                                پیش‌نمایش
                              </span>
                            </button>
                          )}

                          {m.msg_type === 'file' && fileUrl && (
                            <a
                              href={fileUrl}
                              target="_blank"
                              rel="noreferrer"
                              download={m.file_name || true}
                              className={`flex items-center gap-2 rounded-lg px-2.5 py-2 mb-1 border ${
                                isMine
                                  ? 'bg-black/15 border-current/20 text-[var(--accent-ink)]'
                                  : 'bg-[var(--bg-subtle)] border-[var(--border-hairline)] text-[var(--text-ink)]'
                              }`}
                            >
                              <FileText className="w-4 h-4 shrink-0" />
                              <div className="min-w-0 flex-1">
                                <div className="truncate font-semibold text-[11px]">
                                  {m.file_name || 'فایل پیوست'}
                                </div>
                                {m.size_bytes > 0 && (
                                  <div className="text-[10px] opacity-75 tabular-nums">
                                    {formatFileSize(m.size_bytes)}
                                  </div>
                                )}
                              </div>
                              <Download className="w-3.5 h-3.5 shrink-0" />
                            </a>
                          )}

                          {m.body &&
                            !(
                              (m.msg_type === 'voice' && m.body === 'پیام صوتی') ||
                              (m.msg_type === 'image' && m.body === 'تصویر') ||
                              (m.msg_type === 'file' && m.body === m.file_name)
                            ) && <p className="whitespace-pre-wrap break-words">{m.body}</p>}

                          <div
                            className={`text-[9px] mt-1 tabular-nums text-left ${
                              isMine ? 'opacity-75' : 'text-[var(--text-soft)]'
                            }`}
                          >
                            {formatMsgTime(m.created_at)}
                          </div>
                        </div>
                      </div>
                    )
                  })
                )}
                <div ref={messagesEndRef} />
              </div>

              {/* Composer */}
              <div className="p-2.5 border-t border-[var(--border-hairline)] bg-[var(--bg-surface)]">
                <input
                  ref={imageInputRef}
                  type="file"
                  accept="image/*"
                  className="hidden"
                  onChange={(e) => handleFileSelect(e, 'image')}
                />
                <input
                  ref={fileInputRef}
                  type="file"
                  className="hidden"
                  onChange={(e) => handleFileSelect(e, 'file')}
                />

                {recording ? (
                  <div className="flex items-center justify-between gap-2 rounded-xl bg-[var(--danger-soft)] border border-[var(--danger)]/30 px-3 py-2">
                    <div className="flex items-center gap-2 text-xs font-semibold text-[var(--danger)]">
                      <span className="w-2.5 h-2.5 rounded-full bg-[var(--danger)] animate-pulse" />
                      <span>در حال ضبط صدا</span>
                      <span className="tabular-nums">{formatTimer(recordSeconds)}</span>
                    </div>
                    <div className="flex items-center gap-1.5">
                      <button
                        type="button"
                        onClick={() => stopRecording(true)}
                        className="ops-btn ops-btn-ghost !p-1.5 text-[var(--text-muted)]"
                        title="لغو ضبط"
                      >
                        <Trash2 className="w-4 h-4" />
                      </button>
                      <button
                        type="button"
                        onClick={() => stopRecording(false)}
                        className="ops-btn ops-btn-primary !py-1 !px-2.5 text-xs"
                        title="ارسال پیام صوتی"
                      >
                        <Square className="w-3 h-3 fill-current" />
                        <span>ارسال</span>
                      </button>
                    </div>
                  </div>
                ) : (
                  <form onSubmit={handleSendText} className="flex items-center gap-1.5">
                    <button
                      type="button"
                      disabled={sending}
                      onClick={() => imageInputRef.current?.click()}
                      className="ops-btn ops-btn-ghost !p-1.5"
                      title="ارسال تصویر"
                    >
                      <ImageIcon className="w-4 h-4" />
                    </button>
                    <button
                      type="button"
                      disabled={sending}
                      onClick={() => fileInputRef.current?.click()}
                      className="ops-btn ops-btn-ghost !p-1.5"
                      title="ارسال فایل"
                    >
                      <Paperclip className="w-4 h-4" />
                    </button>
                    <button
                      type="button"
                      disabled={sending}
                      onClick={startRecording}
                      className="ops-btn ops-btn-ghost !p-1.5"
                      title="ضبط پیام صوتی"
                    >
                      <Mic className="w-4 h-4" />
                    </button>
                    <input
                      type="text"
                      value={text}
                      onChange={(e) => setText(e.target.value)}
                      placeholder="پیام خود را بنویسید..."
                      className="ops-input !py-1.5 text-xs flex-1"
                      disabled={sending}
                    />
                    <button
                      type="submit"
                      disabled={sending || !text.trim()}
                      className="ops-btn ops-btn-primary !p-2"
                      title="ارسال پیام"
                    >
                      <Send className="w-3.5 h-3.5" />
                    </button>
                  </form>
                )}
              </div>
            </div>
          )}
        </div>
      )}
      <ImagePreviewModal
        image={previewImage}
        onClose={() => setPreviewImage(null)}
      />
    </>
  )
}
