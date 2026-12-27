import { ArrowRight, FileSpreadsheet } from 'lucide-react'
import { Example } from './Example'
import { useWorkspace } from '../../app/context'
export function Empty() {
  const { importOrder, actor } = useWorkspace()
  return (
    <div className="empty-start">
      <svg className="paper-art" aria-hidden="true" viewBox="0 0 250 162" fill="none">
        <ellipse cx="123" cy="144" rx="90" ry="7" fill="#ecf1f5" />
        <path d="M37 121h181M54 132h132" stroke="#d7e3ed" strokeLinecap="round" strokeWidth="2" />
        <g transform="rotate(-13 110 86)">
          <rect
            x="69"
            y="26"
            width="79"
            height="106"
            rx="9"
            stroke="#a9bfce"
            strokeWidth="2.5"
            fill="#edf4fa"
          />
          <path
            d="M84 44h44M84 54h44M84 64h44M84 74h44M84 84h44"
            stroke="#bbcedb"
            strokeWidth="4"
            strokeLinecap="round"
          />
        </g>
        <g transform="rotate(7 143 80)">
          <path
            d="M106 20h52l28 28v73a10 10 0 0 1-10 10h-70a10 10 0 0 1-10-10V30a10 10 0 0 1 10-10Z"
            fill="#fff"
            stroke="#48627e"
            strokeWidth="2.5"
          />
          <path d="M158 20v19a9 9 0 0 0 9 9h19" fill="#e1ecf3" stroke="#48627e" strokeWidth="2.5" />
          <path d="M111 41h28" stroke="#008679" strokeWidth="6" strokeLinecap="round" />
          <path
            d="M111 59h54M111 69h54M111 79h18M111 89h18M111 99h10"
            stroke="#c6d6e0"
            strokeWidth="4"
            strokeLinecap="round"
          />
        </g>
        <path d="m181 120 22 21" stroke="#0f3955" strokeWidth="10" strokeLinecap="round" />
        <circle cx="163" cy="103" r="28" fill="#d9f6ec" stroke="white" strokeWidth="9" />
        <circle cx="163" cy="103" r="28" stroke="#007f74" strokeWidth="5" />
        <path
          d="m151 103 8 8 16-17"
          stroke="#007f74"
          strokeWidth="5"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <path
          d="m40 72 8 1m-4-5-1 9m153-58 9 1m-4-5-1 9"
          stroke="#66afa5"
          strokeWidth="3"
          strokeLinecap="round"
        />
      </svg>
      <h2>Здесь появятся счета</h2>
      <p>Загрузите счёт в PDF, JPG или PNG. Для сравнения цен и количества добавьте заказ из Excel.</p>
      <button className="button" onClick={importOrder}>
        <FileSpreadsheet />
        Импортировать заказ
        <ArrowRight />
      </button>
      {actor.profile === 'demo' && <Example />}
    </div>
  )
}
