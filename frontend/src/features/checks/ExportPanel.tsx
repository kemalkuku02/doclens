import { Download, FileJson } from 'lucide-react'
import type { InvoiceView } from '../../api/client'

export function ExportPanel({ data }: { data: InvoiceView }) {
  if (!data.check || !data.allowed_actions.includes('export')) return null
  const report = '/api/v1/checks/' + encodeURIComponent(data.check.id) + '/export?format='
  return (
    <>
      <a
        className="icon-btn"
        href={report + 'json'}
        aria-label="Скачать JSON"
        title="Скачать JSON"
        download
      >
        <FileJson />
      </a>
      <a className="button" href={report + 'xlsx'} download>
        <Download />
        Отчёт XLSX
      </a>
    </>
  )
}
