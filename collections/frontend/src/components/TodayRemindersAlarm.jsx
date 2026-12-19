import React from 'react'
import { formatIsoToJalali, toFaDigits } from '../jalali'

function ReminderRow({ task, isOverdue, busyTaskId, onOpenCase, onCompleteTask }) {
  const isBusy = busyTaskId === task.id
  return (
    <div
      className={`rounded-xl border px-3.5 py-2.5 flex flex-wrap items-center justify-between gap-2.5 ${
        isOverdue
          ? 'border-red-500/35 bg-red-500/10'
          : 'border-amber-500/35 bg-[#0d1d2a]/90'
      }`}
    >
      <div className="min-w-0 flex-1 space-y-0.5">
        <div className="flex flex-wrap items-center gap-2">
          <span
            className={`px-2 py-0.5 rounded-full text-[11px] font-bold border ${
              isOverdue
                ? 'border-red-400/50 bg-red-500/20 text-red-200'
                : 'border-amber-400/50 bg-amber-500/20 text-amber-200'
            }`}
          >
            {isOverdue ? 'معوق' : 'امروز'}
          </span>
          <span className="font-bold text-sm text-[#eef6f7] truncate">
            {task.customer_name || '—'}
          </span>
          {task.branch_name && (
            <span className="text-[11px] text-[#93acb6] rounded-md border border-[#1f3a4a] px-2 py-0.5">
              {task.branch_name}
            </span>
          )}
        </div>
        <div className="text-xs text-[#c7dae0] flex flex-wrap items-center gap-2">
          <span className="font-medium">{task.title}</span>
          {task.due_date && (
            <span className="text-[#93acb6] num-fa">
              · موعد: {formatIsoToJalali(task.due_date)}
            </span>
          )}
        </div>
      </div>

      <div className="flex items-center gap-2 shrink-0">
        <button
          type="button"
          onClick={() => onOpenCase(task.case_id)}
          className="rounded-lg border border-teal-500/40 bg-teal-500/15 hover:bg-teal-500/25 px-3 py-1.5 text-xs font-bold text-teal-200 cursor-pointer transition"
        >
          باز کردن پرونده
        </button>
        <button
          type="button"
          disabled={isBusy}
          onClick={() => onCompleteTask(task.id)}
          className="rounded-lg border border-emerald-500/40 bg-emerald-500/15 hover:bg-emerald-500/25 disabled:opacity-50 px-3 py-1.5 text-xs font-bold text-emerald-200 cursor-pointer transition"
        >
          {isBusy ? '...' : 'انجام شد ✓'}
        </button>
      </div>
    </div>
  )
}

export function TodayAlarmBanner({
  userName,
  todayTasks = [],
  overdueTasks = [],
  busyTaskId = null,
  onOpenCase,
  onCompleteTask,
  onGoToWorklist,
  onDismiss,
}) {
  const todayCount = todayTasks.length
  const overdueCount = overdueTasks.length
  const totalCount = todayCount + overdueCount
  if (totalCount === 0) return null

  const previewItems = [
    ...todayTasks.map((t) => ({ task: t, isOverdue: false })),
    ...overdueTasks.map((t) => ({ task: t, isOverdue: true })),
  ].slice(0, 4)

  const remaining = totalCount - previewItems.length

  return (
    <div
      role="alert"
      className={`mb-5 rounded-2xl border p-4 shadow-lg space-y-3 ${
        overdueCount > 0 && todayCount === 0
          ? 'border-red-500/45 bg-gradient-to-l from-red-500/15 via-[#131d29] to-[#0d1d2a]'
          : 'border-amber-500/45 bg-gradient-to-l from-amber-500/15 via-[#13202c] to-[#0d1d2a]'
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-2.5">
          <span className="inline-flex h-8 w-8 items-center justify-center rounded-xl bg-amber-500/20 border border-amber-400/40 text-base animate-pulse">
            🔔
          </span>
          <div>
            <div className="text-sm font-extrabold text-amber-200">
              آلارم یادآوری — کارهای امروز شما{userName ? ` (${userName})` : ''}
            </div>
            <div className="text-[11px] text-[#b8cdd4] mt-0.5">
              یادآوری‌های موعددار امروز و معوق که به نام شما ثبت شده‌اند
            </div>
          </div>
          <div className="flex items-center gap-1.5 mr-1">
            <span className="px-2.5 py-0.5 rounded-full border border-amber-400/45 bg-amber-500/20 text-amber-200 text-xs font-bold num-fa">
              امروز: {toFaDigits(todayCount)}
            </span>
            {overdueCount > 0 && (
              <span className="px-2.5 py-0.5 rounded-full border border-red-400/45 bg-red-500/20 text-red-200 text-xs font-bold num-fa">
                معوق: {toFaDigits(overdueCount)}
              </span>
            )}
          </div>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={onGoToWorklist}
            className="rounded-xl border border-teal-500/40 bg-teal-500/15 hover:bg-teal-500/25 px-3.5 py-1.5 text-xs font-bold text-teal-200 cursor-pointer transition"
          >
            مشاهده همه در کارتابل
          </button>
          <button
            type="button"
            onClick={onDismiss}
            className="rounded-xl border border-[#294453] hover:bg-[#162d3d] px-3 py-1.5 text-xs text-[#b8cdd4] cursor-pointer transition"
          >
            فعلاً ببند
          </button>
        </div>
      </div>

      <div className="space-y-2">
        {previewItems.map(({ task, isOverdue }) => (
          <ReminderRow
            key={task.id}
            task={task}
            isOverdue={isOverdue}
            busyTaskId={busyTaskId}
            onOpenCase={onOpenCase}
            onCompleteTask={onCompleteTask}
          />
        ))}
      </div>

      {remaining > 0 && (
        <div className="text-xs text-[#93acb6] num-fa">
          و {toFaDigits(remaining)} یادآوری دیگر — برای مشاهده کامل روی «مشاهده همه در کارتابل» یا زنگوله بالای صفحه کلیک کنید.
        </div>
      )}
    </div>
  )
}

export function TodayAlarmModal({
  userName,
  todayTasks = [],
  overdueTasks = [],
  busyTaskId = null,
  onOpenCase,
  onCompleteTask,
  onGoToWorklist,
  onClose,
}) {
  const totalCount = todayTasks.length + overdueTasks.length

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 p-4 backdrop-blur-xs"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl max-h-[85vh] flex flex-col rounded-2xl border border-[#1f3a4a] bg-[#0b1925] shadow-2xl overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="px-5 py-4 border-b border-[#1f3a4a] bg-[#081622] flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <span className="text-lg">🔔</span>
            <div>
              <h2 className="text-base font-extrabold text-[#eef6f7]">
                یادآوری‌ها و کارهای امروز{userName ? ` — ${userName}` : ''}
              </h2>
              <div className="text-xs text-[#93acb6] mt-0.5 num-fa">
                امروز: {toFaDigits(todayTasks.length)} · معوق: {toFaDigits(overdueTasks.length)}
              </div>
            </div>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl border border-[#294453] hover:bg-[#162d3d] px-3 py-1.5 text-xs text-[#b8cdd4] cursor-pointer"
          >
            بستن ✕
          </button>
        </div>

        <div className="p-5 overflow-y-auto space-y-5 flex-1">
          {totalCount === 0 ? (
            <div className="rounded-2xl border border-[#1f3a4a] bg-[#0d1d2a] p-8 text-center text-sm text-[#93acb6]">
              ✅ برای امروز یادآوری باز ندارید.
            </div>
          ) : (
            <>
              {todayTasks.length > 0 && (
                <section className="space-y-2.5">
                  <h3 className="text-sm font-bold text-amber-300 flex items-center gap-2 num-fa">
                    <span>کارهای امروز</span>
                    <span className="px-2 py-0.5 rounded-full text-[11px] border border-amber-400/40 bg-amber-500/15">
                      {toFaDigits(todayTasks.length)}
                    </span>
                  </h3>
                  <div className="space-y-2">
                    {todayTasks.map((task) => (
                      <ReminderRow
                        key={task.id}
                        task={task}
                        isOverdue={false}
                        busyTaskId={busyTaskId}
                        onOpenCase={(id) => {
                          onClose()
                          onOpenCase(id)
                        }}
                        onCompleteTask={onCompleteTask}
                      />
                    ))}
                  </div>
                </section>
              )}

              {overdueTasks.length > 0 && (
                <section className="space-y-2.5">
                  <h3 className="text-sm font-bold text-red-300 flex items-center gap-2 num-fa">
                    <span>کارهای معوق</span>
                    <span className="px-2 py-0.5 rounded-full text-[11px] border border-red-400/40 bg-red-500/15">
                      {toFaDigits(overdueTasks.length)}
                    </span>
                  </h3>
                  <div className="space-y-2">
                    {overdueTasks.map((task) => (
                      <ReminderRow
                        key={task.id}
                        task={task}
                        isOverdue={true}
                        busyTaskId={busyTaskId}
                        onOpenCase={(id) => {
                          onClose()
                          onOpenCase(id)
                        }}
                        onCompleteTask={onCompleteTask}
                      />
                    ))}
                  </div>
                </section>
              )}
            </>
          )}
        </div>

        <div className="px-5 py-3.5 border-t border-[#1f3a4a] bg-[#081622] flex items-center justify-between gap-3">
          <button
            type="button"
            onClick={onGoToWorklist}
            className="rounded-xl border border-teal-500/40 bg-teal-500/15 hover:bg-teal-500/25 px-4 py-2 text-xs font-bold text-teal-200 cursor-pointer transition"
          >
            رفتن به کارتابل
          </button>
          <button
            type="button"
            onClick={onClose}
            className="rounded-xl border border-[#294453] hover:bg-[#162d3d] px-4 py-2 text-xs text-[#b8cdd4] cursor-pointer transition"
          >
            بستن
          </button>
        </div>
      </div>
    </div>
  )
}
