import { useNavigate, useParams } from 'react-router-dom'
import { useQuery } from '@tanstack/react-query'
import { getSabyDocumentDetail } from '../api/deals'
import { SabyDocumentDetailPanel } from '../components/saby/SabyDocumentDetailPanel'

// Отдельная страница карточки документа Saby.
export default function SabyDocumentPage() {
  const { documentId = '' } = useParams<{ documentId: string }>()
  const navigate = useNavigate()

  const detailQuery = useQuery({
    queryKey: ['saby-document-detail', documentId],
    queryFn: () => getSabyDocumentDetail(documentId),
    enabled: Boolean(documentId),
  })

  return (
    <section>
      <button
        type="button"
        onClick={() => navigate('/saby')}
        className="text-sm text-slate-500 hover:text-slate-900"
      >
        ← К списку документов
      </button>

      {documentId ? (
        <SabyDocumentDetailPanel
          key={documentId}
          detailId={documentId}
          query={detailQuery}
          onClose={() => navigate('/saby')}
          closeLabel="К списку"
        />
      ) : (
        <p className="mt-6 text-red-600">Документ не найден.</p>
      )}
    </section>
  )
}
