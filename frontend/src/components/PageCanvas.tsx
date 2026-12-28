import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type PointerEvent } from 'react'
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
type Box = [Point, Point]
const clamp = (v: number, lo = 0, hi = 1) => Math.max(lo, Math.min(hi, v))
function ordered(a: Point, b: Point): Box {
  return [
    [Math.min(a[0], b[0]), Math.min(a[1], b[1])],
    [Math.max(a[0], b[0]), Math.max(a[1], b[1])],
  ]
}
function adjust([[x, y], [right, bottom]]: Box, key: string, resize: boolean): Box {
  const dx = key === 'ArrowRight' ? 0.01 : key === 'ArrowLeft' ? -0.01 : 0
  const dy = key === 'ArrowDown' ? 0.01 : key === 'ArrowUp' ? -0.01 : 0
  if (resize)
    return [
      [x, y],
      [clamp(right + dx, Math.min(right, x + 0.005)), clamp(bottom + dy, Math.min(bottom, y + 0.005))],
    ]
  const mx = clamp(dx, -x, 1 - right),
    my = clamp(dy, -y, 1 - bottom)
  return [
    [x + mx, y + my],
    [right + mx, bottom + my],
  ]
}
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
  const [pointer, setPointer] = useState<Box>()
  const [keyboard, setKeyboard] = useState<Box>()
  const box = pointer ?? keyboard
  const hints = useId()
  const [cursor, setCursor] = useState<number>()
  const [unavailable, markUnavailable] = useState<Set<string>>(new Set())
  const viewport = useRef<HTMLDivElement>(null)
  const svg = useRef<SVGSVGElement>(null)
  const page = data.pages[n - 1]
  const changed = selected?.id
  const base = '/api/v1/invoices/' + data.invoice_id + '/versions/' + data.document_version_id
  const rotated = angle % 180 !== 0
  const lineNumbers = useMemo(
    () => new Map(data.invoice?.lines.map((l, i) => [l.line_id, i + 1])),
    [data.invoice],
  )
  const refs = useMemo(
    () =>
      data.fields.flatMap((f) =>
        f.evidence
          .filter((e) => e.page_no === n && e.version_id === data.document_version_id)
          .map((e) => ({ f, e })),
      ),
    [data.fields, data.document_version_id, n],
  )
  const selectedIndex = Math.max(
    0,
    refs.findIndex(({ f }) => f.id === changed),
  )
  const tabStop = cursor != null && cursor < refs.length ? cursor : selectedIndex
  function startingBox(): Box {
    const bounds = selected?.evidence.find((e) => e.page_no === n)?.bbox
    if (!bounds)
      return [
        [0.4, 0.45],
        [0.6, 0.55],
      ]
    const [x, y, a, b] = bounds
    return ordered(rotatePoint([x, y], angle), rotatePoint([a, b], angle))
  }
  function finish([start, end]: Box) {
    const [[x, y], [a, b]] = ordered(rotatePoint(start, -angle), rotatePoint(end, -angle))
    setPointer(undefined)
    setKeyboard(undefined)
    if (a - x > 0.001 && b - y > 0.001) draw?.({ page_no: n, bbox: [x, y, a, b] })
  }
  useLayoutEffect(() => {
    if (keyboard)
      svg.current?.querySelector('rect')?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' })
  }, [keyboard])
  useEffect(() => {
    setCursor(undefined)
  }, [changed, focusKey, n, base])
  useLayoutEffect(() => {
    const ref = selected?.evidence[0]
    if (ref) setN(selected?.evidence.find((e) => e.page_no === focusPage)?.page_no ?? ref.page_no)
  }, [changed, focusKey, focusPage, selected?.evidence])
  useEffect(() => {
    setFailed(false)
    setPointer(undefined)
    setKeyboard(undefined)
  }, [n, base, angle])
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
        aria-describedby={hints}
        onKeyDown={(e) => {
          if (!draw || e.target !== e.currentTarget || e.altKey || e.ctrlKey || e.metaKey) return
          if (e.key.startsWith('Arrow')) {
            e.preventDefault()
            setKeyboard(adjust(keyboard ?? startingBox(), e.key, e.shiftKey))
          } else if (e.key === 'Enter') {
            e.preventDefault()
            if (keyboard) finish(keyboard)
            else setKeyboard(startingBox())
          }
        }}
      >
        <span className="visually-hidden" id={hints}>
          {draw
            ? 'Стрелки перемещают область. Shift со стрелками меняет размер. Enter выделяет область.'
            : 'Tab переводит фокус на выделенное поле. Для выбора соседнего поля используйте стрелки, для перехода к значению нажмите Enter.'}
        </span>
        {draw && (
          <span className="visually-hidden" role="status">
            {keyboard &&
              'Границы в процентах слева, сверху, справа, снизу — ' +
                keyboard
                  .flat()
                  .map((x) => (x * 100).toFixed(1))
                  .join(', ')}
          </span>
        )}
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
            {[n, n - 1, n + 1]
              .filter((i) => data.pages[i - 1] && (i === n || !unavailable.has(base + '/' + i)))
              .map((i) => (
                <img
                  key={base + '/' + i + ':' + retry}
                  src={base + '/pages/' + i}
                  hidden={i !== n}
                  fetchPriority={i === n ? 'high' : 'low'}
                  width={page.width}
                  height={page.height}
                  draggable="false"
                  alt={i === n ? 'Оригинал, страница ' + n : ''}
                  onError={() => {
                    if (i === n) setFailed(true)
                    else markUnavailable((prev) => new Set(prev).add(base + '/' + i))
                  }}
                  style={{
                    width: rotated ? ratio * 100 + '%' : '100%',
                    height: rotated ? 100 / ratio + '%' : '100%',
                    transform: `translate(-50%, -50%) rotate(${angle}deg)`,
                  }}
                />
              ))}
            <svg
              ref={svg}
              viewBox="0 0 1 1"
              preserveAspectRatio="none"
              className={'evidence' + (draw ? ' drawing' : '')}
              onPointerDown={(e) => {
                if (draw) {
                  e.currentTarget.setPointerCapture(e.pointerId)
                  setKeyboard(undefined)
                  setPointer([coordinate(e), coordinate(e)])
                }
              }}
              onPointerMove={(e) => {
                if (draw && pointer) setPointer([pointer[0], coordinate(e)])
              }}
              onPointerCancel={() => setPointer(undefined)}
              onPointerUp={(e) => {
                if (draw && pointer) finish([pointer[0], coordinate(e)])
              }}
            >
              {refs.map(({ f, e }, i) => (
                <polygon
                  key={f.id + '-' + i}
                  role="button"
                  tabIndex={draw || i !== tabStop ? -1 : 0}
                  aria-hidden={draw ? true : undefined}
                  aria-description={
                    (f.line_id && lineNumbers.has(f.line_id)
                      ? 'Строка ' + lineNumbers.get(f.line_id) + '. '
                      : '') + (f.raw_text ?? 'Введено вручную')
                  }
                  aria-describedby={hints}
                  data-field-id={f.id}
                  onFocus={() => setCursor(i)}
                  aria-label={fieldLabel(f) + ' на странице ' + n}
                  data-active={changed === f.id}
                  points={points(e, angle)}
                  vectorEffect="non-scaling-stroke"
                  onClick={() => {
                    if (!draw) onSelect(f, n)
                  }}
                  onKeyDown={(event) => {
                    if (draw || event.altKey || event.metaKey || event.ctrlKey) return
                    const next: Record<string, number> = {
                      ArrowDown: i + 1,
                      ArrowRight: i + 1,
                      ArrowUp: i - 1,
                      ArrowLeft: i - 1,
                      Home: 0,
                      End: refs.length - 1,
                    }
                    const target = next[event.key]
                    if (target !== undefined) {
                      event.preventDefault()
                      const polygons = svg.current?.querySelectorAll('polygon')
                      polygons?.item(clamp(target, 0, refs.length - 1))?.focus()
                    }
                    if (['Enter', ' '].includes(event.key)) {
                      event.preventDefault()
                      onSelect(f, n)
                    }
                  }}
                >
                  <title>{fieldLabel(f) + ' на странице ' + n}</title>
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
