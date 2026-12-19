import React, { useEffect, useRef, useState } from 'react'
import {
  Bot,
  ExternalLink,
  Send,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import { aiChat } from '../api'
import { formatJalali, toPersianDigits } from '../jalali'

const QUICK_PROMPTS = [
  'ایجاد تسک فوری برای مالی تا پنجشنبه',
  'کارهای معوق وصول و MRP چیه؟',
  'تاییدیه‌های منتظر من',
  'گزارش وضعیت SLA',
]

function renderFormattedText(text) {
  if (!text) return null
  const lines = String(text).split('\n')
  return lines.map((line, idx) => {
    const trimmed = line.trim()
    if (!trimmed) return <div key={idx} className="h-1.5" />

    const isBullet = /^[-•*]\s+/.test(trimmed)
    const rawContent = isBullet ? trimmed.replace(/^[-•*]\s+/, '') : line
    const content = rawContent.replace(/`([^`]+)`/g, '$1')

    // Render **bold** segments cleanly with Persian digits
    const parts = content.split(/(\*\*[^*]+\*\*)/g)
    const rendered = parts.map((part, pIdx) => {
      if (part.startsWith('**') && part.endsWith('**')) {
        return <strong key={pIdx}>{toPersianDigits(part.slice(2, -2))}</strong>
      }
      return <React.Fragment key={pIdx}>{toPersianDigits(part)}</React.Fragment>
    })

    if (isBullet) {
      return (
        <div key={idx} className="flex items-start gap-1.5 pr-1">
          <span className="mt-1.5 w-1.5 h-1.5 rounded-full shrink-0" style={{ backgroundColor: 'var(--accent)' }} />
          <span>{rendered}</span>
        </div>
      )
    }

    return <div key={idx}>{rendered}</div>
  })
}

export default function AiAssistantDrawer({
  open,
  currentUser,
  departments = [],
  onClose,
  onSelectItem,
  onRefresh,
  onToast,
}) {
  const [messages, setMessages] = useState([
    {
      id: 'welcome',
      role: 'assistant',
      text: `سلام ${currentUser?.full_name || 'همکار گرامی'}! من دستیار هوشمند عملیات اکسیر هستم.\nمی‌توانید برای ساخت تسک با زبان طبیعی، بررسی کارهای معوق، گزارش SLA یا مشاهده تاییدیه‌های منتظر از من بپرسید.`,
      items: [],
    },
  ])
  const [input, setInput] = useState('')
  const [loading, setLoading] = useState(false)
  const endRef = useRef(null)

  useEffect(() => {
    if (open) {
      endRef.current?.scrollIntoView({ behavior: 'smooth' })
    }
  }, [messages, open])

  useEffect(() => {
    if (!open) return
    const handleKey = (e) => {
      if (e.key === 'Escape') onClose?.()
    }
    window.addEventListener('keydown', handleKey)
    return () => window.removeEventListener('keydown', handleKey)
  }, [open, onClose])

  if (!open) return null

  const sendPrompt = async (promptText) => {
    const q = (promptText ?? input).trim()
    if (!q || loading) return

    const userMsg = { id: `u_${Date.now()}`, role: 'user', text: q, items: [] }
    setMessages((prev) => [...prev, userMsg])
    if (promptText === undefined) setInput('')
    setLoading(true)

    try {
      const res = await aiChat(q)
      const replyText =
        res?.reply || res?.answer || res?.message || 'پاسخی دریافت شد.'
      const items = []
      if (res?.created_item) items.push(res.created_item)
      if (Array.isArray(res?.items)) items.push(...res.items)
      if (Array.isArray(res?.related_items)) items.push(...res.related_items)

      // Deduplicate by id
      const uniqueItems = []
      const seen = new Set()
      for (const it of items) {
        if (it && it.id && !seen.has(it.id)) {
          seen.add(it.id)
          uniqueItems.push(it)
        }
      }

      setMessages((prev) => [
        ...prev,
        {
          id: `a_${Date.now()}`,
          role: 'assistant',
          text: replyText,
          items: uniqueItems,
          action: res?.action,
        },
      ])

      if (res?.created_item || res?.mutated) {
        onRefresh?.()
      }
    } catch (err) {
      onToast?.(err.message || 'خطا در ارتباط با دستیار هوشمند', 'error')
      setMessages((prev) => [
        ...prev,
        {
          id: `err_${Date.now()}`,
          role: 'assistant',
          text: `درخواست انجام نشد: ${err.message || 'خطای سرور'}`,
          items: [],
        },
      ])
    } finally {
      setLoading(false)
    }
  }

  return (
    <>
      <div className="ops-drawer-backdrop" onClick={onClose} />
      <aside
        className="ops-drawer-panel w-full max-w-md"
        aria-label="دستیار هوشمند اکسیر"
      >
        {/* Header */}
        <div
          className="px-4 py-3.5 border-b flex items-center justify-between shrink-0"
          style={{ borderColor: 'var(--border-hairline)' }}
        >
          <div className="flex items-center gap-2.5">
            <div
              className="w-8 h-8 rounded-lg flex items-center justify-center"
              style={{ backgroundColor: 'var(--accent-soft)', color: 'var(--accent)' }}
            >
              <Bot className="w-4 h-4" />
            </div>
            <div>
              <div className="text-sm font-bold flex items-center gap-1.5">
                دستیار هوشمند عملیات
                <Sparkles className="w-3.5 h-3.5" style={{ color: 'var(--accent)' }} />
              </div>
              <div className="text-[11px]" style={{ color: 'var(--text-soft)' }}>
                ایجاد تسک با زبان طبیعی و گزارش‌گیری لحظه‌ای
              </div>
            </div>
          </div>

          <div className="flex items-center gap-1">
            <button
              type="button"
              onClick={() =>
                setMessages((prev) => (prev.length > 0 ? [prev[0]] : []))
              }
              className="ops-btn ops-btn-ghost p-1.5"
              title="پاک کردن گفتگو"
            >
              <Trash2 className="w-4 h-4" />
            </button>
            <button
              type="button"
              onClick={onClose}
              className="ops-btn ops-btn-ghost p-1.5"
              title="بستن"
            >
              <X className="w-4 h-4" />
            </button>
          </div>
        </div>

        {/* Quick Prompt Chips */}
        <div
          className="px-4 py-2.5 border-b flex flex-wrap gap-1.5 shrink-0"
          style={{
            borderColor: 'var(--border-hairline)',
            backgroundColor: 'var(--bg-canvas)',
          }}
        >
          {QUICK_PROMPTS.map((chip) => (
            <button
              key={chip}
              type="button"
              disabled={loading}
              onClick={() => sendPrompt(chip)}
              className="text-[11px] px-2.5 py-1 rounded-full border transition-colors cursor-pointer hover:border-[var(--accent)]"
              style={{
                borderColor: 'var(--border-strong)',
                backgroundColor: 'var(--bg-surface)',
                color: 'var(--text-ink)',
              }}
            >
              {chip}
            </button>
          ))}
        </div>

        {/* Chat Stream */}
        <div className="flex-1 overflow-y-auto p-4 space-y-3">
          {messages.map((msg) => {
            const isUser = msg.role === 'user'
            return (
              <div
                key={msg.id}
                className={`flex flex-col gap-2 ${isUser ? 'items-start' : 'items-end'}`}
              >
                <div
                  className="max-w-[92%] rounded-xl px-3.5 py-2.5 text-xs leading-relaxed space-y-1"
                  style={{
                    backgroundColor: isUser ? 'var(--accent)' : 'var(--bg-subtle)',
                    color: isUser ? 'var(--accent-ink)' : 'var(--text-ink)',
                  }}
                >
                  {renderFormattedText(msg.text)}
                </div>

                {msg.items && msg.items.length > 0 && (
                  <div className="w-[92%] space-y-1.5">
                    {msg.items.map((it) => {
                      const dept = departments.find((d) => d.id === it.department_id)
                      return (
                        <button
                          key={it.id}
                          type="button"
                          onClick={() => onSelectItem?.(it.id)}
                          className="w-full text-right p-2.5 rounded-lg border flex items-center justify-between gap-2 transition-colors hover:border-[var(--accent)] cursor-pointer"
                          style={{
                            borderColor: 'var(--border-strong)',
                            backgroundColor: 'var(--bg-surface)',
                          }}
                        >
                          <div className="min-w-0">
                            <div className="flex items-center gap-1.5 text-xs font-bold">
                              <span
                                className="font-mono text-[11px] whitespace-nowrap shrink-0"
                                style={{ color: 'var(--accent)' }}
                              >
                                {it.key}
                              </span>
                              <span className="truncate">{it.title}</span>
                            </div>
                            <div className="text-[10px] mt-0.5 flex items-center gap-2" style={{ color: 'var(--text-soft)' }}>
                              {dept && <span>{dept.name_fa}</span>}
                              {it.status_name_fa && <span>• {it.status_name_fa}</span>}
                              {it.due_date_jalali && (
                                <span className="tabular-nums">
                                  • سررسید: {formatJalali(it.due_date_jalali, 'short')}
                                </span>
                              )}
                            </div>
                          </div>
                          <ExternalLink className="w-3.5 h-3.5 shrink-0" style={{ color: 'var(--accent)' }} />
                        </button>
                      )
                    })}
                  </div>
                )}
              </div>
            )
          })}

          {loading && (
            <div className="flex justify-end">
              <div
                className="rounded-xl px-3.5 py-2 text-xs"
                style={{ backgroundColor: 'var(--bg-subtle)', color: 'var(--text-soft)' }}
              >
                در حال پردازش...
              </div>
            </div>
          )}
          <div ref={endRef} />
        </div>

        {/* Input */}
        <form
          onSubmit={(e) => {
            e.preventDefault()
            sendPrompt()
          }}
          className="p-3 border-t flex items-center gap-2 shrink-0"
          style={{ borderColor: 'var(--border-hairline)' }}
        >
          <input
            type="text"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder="دستور یا سوال خود را بنویسید..."
            className="ops-input flex-1 text-xs"
          />
          <button
            type="submit"
            disabled={loading || !input.trim()}
            className="ops-btn ops-btn-primary px-3 py-2"
          >
            <Send className="w-4 h-4" />
          </button>
        </form>
      </aside>
    </>
  )
}
