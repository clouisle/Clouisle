'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { useRouter } from '@/lib/navigation'
import { API_BASE_URL } from '@/lib/constants'
import { ArrowLeft, Key } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { PermissionGuard } from '@/components/permission-guard'
import { ApiDocLayout } from '@/components/api-doc-layout'
import { ApiEndpointDoc } from '@/components/api-endpoint-doc'
import type { KnowledgeBase } from '@/lib/api'

interface KbApiAccessContentProps {
  knowledgeBase: KnowledgeBase
  backHref: string
  onCreateKey: () => void
}

export function KbApiAccessContent({
  knowledgeBase,
  backHref,
  onCreateKey,
}: KbApiAccessContentProps) {
  const t = useTranslations('knowledgeBases')
  const doc = useTranslations('common')
  const router = useRouter()
  const [origin, setOrigin] = React.useState('')

  React.useEffect(() => setOrigin(window.location.origin), [])

  const endpoint = `${origin}${API_BASE_URL}/knowledge-bases/${knowledgeBase.id}/retrieve`
  const labels = {
    parameter: t('apiParameter'),
    type: t('type'),
    required: doc('required'),
    description: t('apiDescription'),
    yes: doc('yes'),
    no: doc('no'),
  }

  const curlSample = `curl --fail-with-body -sS -X POST "${endpoint}" \\
  -H "Authorization: Bearer $API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"query": "How do I reset my password?", "top_k": 5}'`

  const pythonSample = `import requests

response = requests.post(
    "${endpoint}",
    headers={"Authorization": "Bearer YOUR_API_KEY"},
    json={"query": "How do I reset my password?", "top_k": 5},
    timeout=30,
)
response.raise_for_status()
for chunk in response.json()["data"]["results"]:
    print(chunk["document_name"], chunk["score"], chunk["content"])`

  const javascriptSample = `const response = await fetch(
  "${endpoint}",
  {
    method: "POST",
    headers: {
      "Authorization": "Bearer YOUR_API_KEY",
      "Content-Type": "application/json",
    },
    body: JSON.stringify({ query: "How do I reset my password?", top_k: 5 }),
  },
);

const result = await response.json();
for (const chunk of result.data.results) {
  console.log(chunk.document_name, chunk.score, chunk.content);
}`

  const responseSample = JSON.stringify(
    {
      code: 0,
      msg: 'Search completed',
      data: {
        results: [
          {
            chunk_id: '0f6c5b1e-3b8a-4a5f-9c39-8f0d7e1a2b3c',
            document_id: 'a12b3c4d-5e6f-4a7b-8c9d-0e1f2a3b4c5d',
            document_name: 'Handbook.pdf',
            content: 'Open Settings → Security to reset your password.',
            score: 0.87,
          },
        ],
        total: 1,
      },
    },
    null,
    2,
  )

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 items-center justify-between gap-4 border-b px-6 py-2.5">
        <div className="flex min-w-0 items-center gap-3">
          <Button
            variant="ghost"
            size="icon"
            aria-label={doc('back')}
            onClick={() => router.push(backHref)}
          >
            <ArrowLeft className="h-4 w-4" />
          </Button>
          <div className="min-w-0">
            <h1 className="text-base font-medium leading-tight">{t('apiAccessTitle')}</h1>
            <p className="text-xs text-muted-foreground truncate">
              {knowledgeBase.name} · {t('apiAccessDescription')}
            </p>
          </div>
        </div>
        <PermissionGuard permission="apikey:create">
          <Button className="shrink-0" onClick={onCreateKey}>
            <Key className="mr-2 h-4 w-4" />
            {t('apiCreateKey')}
          </Button>
        </PermissionGuard>
      </div>

      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <ApiDocLayout label={t('apiEndpoint')} groups={[]}>
          <div className="mx-auto max-w-5xl space-y-8 p-6">
            <ApiEndpointDoc
              method="POST"
              title={t('apiEndpoint')}
              url={endpoint}
              description={t('apiEndpointDescription')}
              auth={t('apiAuthHint')}
              bodyFields={[
                {
                  name: 'query',
                  type: 'string',
                  required: true,
                  description: t('apiQueryDescription'),
                },
                {
                  name: 'top_k',
                  type: 'integer',
                  required: false,
                  description: t('apiTopKDescription'),
                },
              ]}
              examples={[
                { label: 'cURL', code: curlSample, language: 'bash' },
                { label: 'Python', code: pythonSample, language: 'python' },
                { label: 'JavaScript', code: javascriptSample, language: 'javascript' },
              ]}
              response={responseSample}
              notes={[t('apiRateLimitNote'), t('apiSecurityNote')]}
              labels={labels}
            />
          </div>
        </ApiDocLayout>
      </div>

    </div>
  )
}
