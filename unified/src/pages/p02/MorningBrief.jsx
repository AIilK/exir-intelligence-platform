import { useState } from 'react'
import { Link } from 'react-router-dom'

import { number, query, route, toman, useP02Data } from './api.js'
import { State } from './Cases.jsx'

const SEV_META = {
  critical: { label: 'بحرانی', cls: 'p02-badge-danger' },
  warning: { label: 'هشدار', cls: 'p02-badge-warn' },
  info: { label: 'اطلاع', cls: 'p02-badge-info' },
}

const QUICK_PROMPTS = [
  'امروز کدوم شعب بیشترین سفارش ناقص یا درخواست معطل بالای ۲۰۰ میلیون دارن؟',
  'یک خلاصه مدیریتی از گلوگاه‌های امروز هیبرید بده',
  'بیشترین دلایل عدم خرید مشتریان در ویزیت‌های میدانی چیه؟',
]

export default function MorningBrief({ revision }) {
  const brief = useP02Data('/morning-brief', revision)
  const [copied, setCopied] = useState(false)
  const [question, setQuestion] = useState('')
  const [chatBusy, setChatBusy] = useState(false)
  const [chatAnswer, setChatAnswer] = useState(null)
  const [chatError, setChatError] = useState('')

  const data = brief.data

  const copySummary = async () => {
    if (!data?.plain_summary) return
    try {
      await navigator.clipboard.writeText(data.plain_summary)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 2500)
    } catch {
      setCopied(false)
    }
  }

  const askAssistant = async (promptText) => {
    const q = (promptText ?? question).trim()
    if (!q || chatBusy) return
    setQuestion(q)
    setChatBusy(true)
    setChatError('')
    try {
      const res = await fetch('/api/v1/chatbot/ask', {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ message: q, history: [], view: 'sales' }),
      })
      if (res.status === 403) {
        setChatError('حساب شما مجوز ماژول «دستیار هوشمند (چت‌بات)» را ندارد؛ خلاصهٔ بالا از سرویس قطعی خوانده شده است.')
        setChatAnswer(null)
        return
      }
      if (!res.ok) {
        setChatError('پاسخ دستیار هوشمند موقتاً در دسترس نیست.')
        return
      }
      const payload = await res.json()
      setChatAnswer(payload)
    } catch {
      setChatError('خطا در ارتباط با سرویس دستیار هوشمند.')
    } finally {
      setChatBusy(false)
    }
  }

  return <section className="u-card p02-brief-card">
    <header className="u-card-head">
      <div>
        <h2>خلاصه صبحگاهی و گلوگاه‌های امروز هیبرید</h2>
        <p className="u-note">
          {data ? data.headline : 'در حال جمع‌بندی گلوگاه‌های امروز…'}
        </p>
      </div>
      {data && (
        <div className="p02-row">
          <button type="button" className="u-btn" onClick={copySummary}>
            {copied ? 'خلاصه کپی شد ✓' : 'کپی خلاصه صبحگاهی'}
          </button>
        </div>
      )}
    </header>

    <State value={brief} />

    {data && <>
      <div className="p02-grid p02-dashboard">
        <div>
          <h3>اولویت‌های اقدام امروز</h3>
          {!data.priorities?.length ? (
            <p className="u-note">امروز گلوگاه بحرانی در شعب مجاز مشاهده نشد.</p>
          ) : (
            <ul className="p02-work">
              {data.priorities.map((p) => {
                const meta = SEV_META[p.severity] || SEV_META.info
                return (
                  <li key={p.code} className="p02-brief-item">
                    <div className="p02-brief-item-head">
                      <span className={`p02-badge ${meta.cls}`}>{meta.label}</span>
                      <Link to={query(route, { tab: p.tab, focus: p.focus })}>
                        <strong>{p.title}</strong>
                      </Link>
                    </div>
                    <small className="u-sub">{p.detail}</small>
                  </li>
                )
              })}
            </ul>
          )}
        </div>

        <div>
          <h3>شعب دارای بیشترین گلوگاه</h3>
          {!data.top_branches?.length ? (
            <p className="u-note">داده‌ای از گلوگاه شعب ثبت نشده است.</p>
          ) : (
            <div className="p02-table">
              <table>
                <thead>
                  <tr>
                    <th>شعبه</th><th>تأیید معطل</th><th>سفارش ناقص</th><th>کسری پیش از فاکتور</th><th>پیگیری باز</th>
                  </tr>
                </thead>
                <tbody>
                  {data.top_branches.slice(0, 6).map((b) => (
                    <tr key={b.scope}>
                      <td>{b.branch_name}</td>
                      <td>
                        {number(b.pending_approvals)}
                        {b.over_200m_approvals > 0 ? <small className="u-sub">{number(b.over_200m_approvals)} بالای ۲۰۰م</small> : null}
                      </td>
                      <td>{number(b.partial_orders)}{b.cross_month_orders ? ` (+${number(b.cross_month_orders)} انتقالی)` : ''}</td>
                      <td>
                        {b.shortage_skus ? `${number(b.shortage_skus)} قلم (${toman(b.shortage_value_toman * 10)})` : '۰'}
                      </td>
                      <td>{number(b.active_tasks)}{b.overdue_tasks ? ` (${number(b.overdue_tasks)} معوق)` : ''}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>

      <div className="p02-brief-chat">
        <div className="p02-brief-chat-head">
          <strong>پرسش سریع از دستیار هوشمند هیبرید</strong>
        </div>
        <div className="p02-presets">
          {QUICK_PROMPTS.map((q) => (
            <button key={q} type="button" className="u-btn" disabled={chatBusy} onClick={() => askAssistant(q)}>
              {q}
            </button>
          ))}
        </div>
        <form
          className="p02-brief-chat-form"
          onSubmit={(e) => {
            e.preventDefault()
            askAssistant()
          }}
        >
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="سؤال مدیریتی درباره صف تأیید، سفارش ناقص، کسری یا دلایل عدم خرید..."
            maxLength={500}
          />
          <button type="submit" className="u-btn primary" disabled={chatBusy || !question.trim()}>
            {chatBusy ? 'در حال بررسی…' : 'بپرس'}
          </button>
        </form>
        {chatError && <p role="alert" className="u-pending err">{chatError}</p>}
        {chatAnswer && (
          <div className="p02-brief-answer" role="status">
            <pre className="p02-brief-answer-text">{chatAnswer.answer}</pre>
            <small className="u-sub">
              حالت پاسخ: {chatAnswer.mode}
              {chatAnswer.tools?.length ? ` · ابزارها: ${chatAnswer.tools.join('، ')}` : ''}
            </small>
          </div>
        )}
      </div>
    </>}
  </section>
}
