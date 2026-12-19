import React, { useEffect, useState } from 'react'
import { Download, RotateCcw, X, ZoomIn, ZoomOut } from 'lucide-react'
import { toPersianDigits } from '../jalali'

export default function ImagePreviewModal({ image, onClose }) {
  const [zoom, setZoom] = useState(1)

  useEffect(() => {
    setZoom(1)
  }, [image?.src])

  useEffect(() => {
    if (!image) return undefined
    function onKeyDown(e) {
      if (e.key === 'Escape') {
        e.preventDefault()
        e.stopPropagation()
        onClose?.()
      }
    }
    window.addEventListener('keydown', onKeyDown, true)
    return () => window.removeEventListener('keydown', onKeyDown, true)
  }, [image, onClose])

  if (!image) return null

  return (
    <div
      dir="rtl"
      className="fixed inset-0 z-[90] flex flex-col bg-black/85 backdrop-blur-sm"
      onClick={() => onClose?.()}
    >
      {/* Top Toolbar */}
      <div
        className="flex items-center justify-between gap-3 px-4 py-3 border-b border-white/10 bg-black/40 text-white shrink-0"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-xs font-semibold truncate max-w-[40vw]">
            {image.filename || 'پیش‌نمایش تصویر'}
          </span>
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setZoom((z) => Math.max(0.5, Number((z - 0.25).toFixed(2))))}
            title="کوچک‌نمایی"
            className="p-2 rounded-lg text-white/80 hover:text-white hover:bg-white/10 transition-colors"
          >
            <ZoomOut size={16} />
          </button>
          <span className="text-xs tabular-nums w-12 text-center text-white/85">
            {toPersianDigits(Math.round(zoom * 100))}٪
          </span>
          <button
            type="button"
            onClick={() => setZoom((z) => Math.min(3, Number((z + 0.25).toFixed(2))))}
            title="بزرگ‌نمایی"
            className="p-2 rounded-lg text-white/80 hover:text-white hover:bg-white/10 transition-colors"
          >
            <ZoomIn size={16} />
          </button>
          {zoom !== 1 && (
            <button
              type="button"
              onClick={() => setZoom(1)}
              title="اندازه واقعی"
              className="p-2 rounded-lg text-white/80 hover:text-white hover:bg-white/10 transition-colors"
            >
              <RotateCcw size={15} />
            </button>
          )}

          <a
            href={image.src}
            download={image.filename || 'image'}
            className="mr-2 inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-xs font-semibold bg-[var(--accent)] text-[var(--accent-ink)] hover:opacity-90 transition-opacity"
          >
            <Download size={14} />
            دانلود تصویر
          </a>

          <button
            type="button"
            onClick={() => onClose?.()}
            title="بستن (Esc)"
            className="p-2 rounded-lg text-white/80 hover:text-white hover:bg-white/10 transition-colors"
          >
            <X size={18} />
          </button>
        </div>
      </div>

      {/* Image Viewport */}
      <div className="flex-1 overflow-auto flex items-center justify-center p-4">
        <img
          src={image.src}
          alt={image.filename || 'پیش‌نمایش تصویر'}
          onClick={(e) => e.stopPropagation()}
          style={{ transform: `scale(${zoom})` }}
          className="max-h-[82vh] max-w-[92vw] object-contain rounded-xl shadow-2xl transition-transform duration-150 select-none"
        />
      </div>
    </div>
  )
}
