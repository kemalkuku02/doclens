import { useEffect, useLayoutEffect, useRef, useState, type PointerEvent } from 'react'
import {
  ArrowDownToLine,
  ChevronLeft,
  ChevronRight,
  Minus,
  Plus,
  RotateCw,
  ScanLine,
  RefreshCw,
} from 'lucide-react'
import type { Field, InvoiceView, Types } from '../api/client'
import { fieldLabel } from '../features/review/fields'

type Point = [number, number]
type Ref = Types['Evidence']
export type ManualRegion = Types['Region']
export function rotatePoint([x, y]: Point, angle: number): Point {
  switch (((angle % 360) + 360) % 360) {
    case 90:
      return [1 - y, x]
    case 180:
      return [1 - x, 1 - y]
    case 270:
      return [y, 1 - x]
    default:
      return [x, y]
  }
}
function points(ref: Ref, angle: number) {
  const [x, y, x1, y1] = ref.bbox
  const vertices: Point[] = ref.polygon.length
    ? ref.polygon
    : [
        [x, y],
        [x1, y],
        [x1, y1],
        [x, y1],
      ]
  return vertices.map((v) => rotatePoint(v, angle).join(',')).join(' ')
}
interface Props {
  data: InvoiceView
  selected?: Field
  onSelect: (field: Field, page: number) => void
  focusPage?: number
  focusKey: number
  draw?: (region: ManualRegion) => void
}
export function PageCanvas({ data, selected, onSelect, focusKey, focusPage, draw }: Props) {
  const [n, setN] = useState(selected?.evidence[0]?.page_no ?? 1)
  const [zoom, setZoom] = useState(100)
  const [angle, setAngle] = useState(0)
  const [failed, setFailed] = useState(false)
  const [retry, setRetry] = useState(0)
  const [box, setBox] = useState<Point[]>()
  const viewport = useRef<HTMLDivElement>(null)
  const svg = useRef<SVGSVGElement>(null)
  const page = data.pages[n - 1]
  const changed = selected?.id
  const base = '/api/v1/invoices/' + data.invoice_id + '/versions/' + data.document_version_id
  const rotated = angle % 180 !== 0
  const refs = data.fields.flatMap((f) =>
    f.evidence
      .filter((e) => e.page_no === n && e.version_id === data.document_version_id)
      .map((e) => ({ f, e })),
  )
  useLayoutEffect(() => {
    const ref = selected?.evidence[0]
    if (ref) setN(selected?.evidence.find((e) => e.page_no === focusPage)?.page_no ?? ref.page_no)
  }, [changed, focusKey, focusPage, selected?.evidence])
  useEffect(() => {
    setFailed(false)
    setBox(undefined)
  }, [n, base])
  useLayoutEffect(() => {
    const parent = viewport.current
    const target = svg.current?.querySelector('[data-active="true"]')
    if (!parent || !target) return
    const center = () => {
      const frame = parent.getBoundingClientRect()
      const rect = target.getBoundingClientRect()
      if (!frame.width || !rect.height) return
      parent.scrollTop += rect.top - frame.top + (rect.height - parent.clientHeight) / 2
      parent.scrollLeft += rect.left - frame.left + (rect.width - parent.clientWidth) / 2
    }
    center()
    if (typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(center)
    observer.observe(parent)
    return () => observer.disconnect()
  }, [n, zoom, angle, changed, focusKey, failed, refs.length])
  if (!page) return <div className="empty-small">Страницы ещё недоступны</div>
  const ratio = page.width / page.height
  const picture = rotated ? 1 / ratio : ratio
  function coordinate(e: PointerEvent<SVGSVGElement>): Point {
    const area = e.currentTarget.getBoundingClientRect()
    const clamp = (v: number) => Math.max(0, Math.min(1, v))
    return [clamp((e.clientX - area.x) / area.width), clamp((e.clientY - area.y) / area.height)]
  }
  return (
    <section className="source card" aria-label="Оригинал документа">
      <div className="source-top">
        <h2>Оригинал</h2>
        <div className="row source-pages">
          <button
            type="button"
            className="icon-btn"
            disabled={n <= 1}
            onClick={() => setN(n - 1)}
            aria-label="Предыдущая страница"
          >
            <ChevronLeft />
          </button>
          <span aria-live="polite">
            {n} из {data.pages.length}
          </span>
          <button
            type="button"
            className="icon-btn"
            disabled={n >= data.pages.length}
            onClick={() => setN(n + 1)}
            aria-label="Следующая страница"
          >
            <ChevronRight />
          </button>
        </div>
        <div className="row source-zoom">
          <button
            type="button"
            className="icon-btn"
            aria-label="Уменьшить"
            disabled={zoom <= 50}
            onClick={() => setZoom(zoom - 10)}
          >
            <Minus />
          </button>
          <span>{zoom}%</span>
          <button
            type="button"
            className="icon-btn"
            disabled={zoom >= 350}
            onClick={() => setZoom(zoom + 10)}
            aria-label="Увеличить"
          >
            <Plus />
          </button>
          <button
            type="button"
            className="icon-btn"
            title="По ширине"
            aria-label="По ширине"
            onClick={() => setZoom(100)}
          >
            <ScanLine />
          </button>
          <button
            type="button"
            className="icon-btn"
            title="Повернуть"
            aria-label="Повернуть"
            onClick={() => setAngle((angle + 90) % 360)}
          >
            <RotateCw />
          </button>
          <a
            className="icon-btn"
            aria-label="Скачать оригинал"
            title="Скачать оригинал"
            href={base + '/original'}
            download
          >
            <ArrowDownToLine />
          </a>
        </div>
      </div>
      <div
        ref={viewport}
        className="page-scroll"
        role="region"
        aria-label="Область страницы"
        tabIndex={0}
      >
        {failed ? (
          <div className="empty-small" role="alert">
            <p>Страница недоступна. Проверьте соединение и доступ к оригиналу.</p>
            <button
              type="button"
              className="button"
              onClick={() => {
                setFailed(false)
                setRetry(retry + 1)
              }}
            >
              <RefreshCw />
              Повторить
            </button>
          </div>
        ) : (
          <div className="paper" style={{ width: zoom + '%', aspectRatio: String(picture) }}>
            <img
              key={base + n + ':' + retry}
              src={base + '/pages/' + n}
              width={page.width}
              height={page.height}
              draggable="false"
              alt={'Оригинал, страница ' + n}
              onError={() => setFailed(true)}
              style={{
                width: rotated ? ratio * 100 + '%' : '100%',
                height: rotated ? 100 / ratio + '%' : '100%',
                transform: `translate(-50%, -50%) rotate(${angle}deg)`,
              }}
            />
            <svg
              ref={svg}
              viewBox="0 0 1 1"
              preserveAspectRatio="none"
              className={'evidence' + (draw ? ' drawing' : '')}
              onPointerDown={(e) => {
                if (draw) {
                  e.currentTarget.setPointerCapture(e.pointerId)
                  setBox([coordinate(e), coordinate(e)])
                }
              }}
              onPointerMove={(e) => {
                if (draw && box?.[0]) setBox([box[0], coordinate(e)])
              }}
              onPointerCancel={() => setBox(undefined)}
              onPointerUp={(e) => {
                if (!draw || !box?.[0]) return
                const [a, b] = rotatePoint(box[0], -angle)
                const [c, d] = rotatePoint(coordinate(e), -angle)
                setBox(undefined)
                if (Math.abs(a - c) > 0.001 && Math.abs(b - d) > 0.001)
                  draw({
                    page_no: n,
                    bbox: [Math.min(a, c), Math.min(b, d), Math.max(a, c), Math.max(b, d)],
                  })
              }}
            >
              {refs.map(({ f, e }, i) => (
                <polygon
                  key={f.id + '-' + i}
                  role="button"
                  tabIndex={draw ? -1 : 0}
                  aria-label={fieldLabel(f) + ' на странице ' + n}
                  data-active={changed === f.id}
                  points={points(e, angle)}
                  vectorEffect="non-scaling-stroke"
                  onClick={() => {
                    if (!draw) onSelect(f, n)
                  }}
                  onKeyDown={(event) => {
                    if (!draw && ['Enter', ' '].includes(event.key)) {
                      event.preventDefault()
                      onSelect(f, n)
                    }
                  }}
                >
                  <title>
                    {fieldLabel(f)} · {f.raw_text ?? 'Введено вручную'}
                  </title>
                </polygon>
              ))}
              {box?.[0] && box[1] && (
                <rect
                  x={Math.min(box[0][0], box[1][0])}
                  y={Math.min(box[0][1], box[1][1])}
                  width={Math.abs(box[0][0] - box[1][0])}
                  height={Math.abs(box[0][1] - box[1][1])}
                  vectorEffect="non-scaling-stroke"
                />
              )}
            </svg>
          </div>
        )}
      </div>
    </section>
  )
}
