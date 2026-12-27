import { Link, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { ArrowLeft, Download } from 'lucide-react'
import { api } from '../../api/client'
import { money } from '../../app/format'
import { Busy, ErrorBox, Status } from '../../components/ui'
import { processing } from '../inbox/Inbox'
export function Review() {
  const { id = '' } = useParams()
  const item = useQuery({
    queryKey: ['invoice', id],
    queryFn: () => api.getInvoice(id),
    refetchInterval: (query) =>
      query.state.data && processing(query.state.data.processing_status) ? 1200 : false,
  })
  const data = item.data
  return (
    <div className="page stack">
      <Link to="/inbox" className="link">
        <ArrowLeft />
        Входящие
      </Link>
      {item.isPending ? (
        <Busy />
      ) : item.error ? (
        <ErrorBox error={item.error} retry={() => void item.refetch()} />
      ) : (
        data && (
          <>
            <div className="page-heading">
              <h1>{data.invoice?.number ? 'Счёт № ' + data.invoice.number : data.filename}</h1>
              <Status status={data.check?.check_status ?? data.processing_status} />
            </div>
            <div className="panel stack">
              {processing(data.processing_status) && <Busy text="Обрабатываем счёт…" />}
              {data.invoice && (
                <>
                  <h2>{data.invoice.supplier_name}</h2>
                  <p>{money(data.invoice.total)}</p>
                </>
              )}
              {data.diagnostics.map((p) => (
                <p key={p}>{p}</p>
              ))}
              {data.check?.findings.map((f) => (
                <p key={f.id}>{f.explanation}</p>
              ))}
              <a
                className="link"
                download
                href={`/api/v1/invoices/${id}/versions/${data.document_version_id}/original`}
              >
                <Download />
                Скачать оригинал
              </a>
            </div>
          </>
        )
      )}
    </div>
  )
}
