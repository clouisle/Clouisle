'use client'

import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { useRouter } from '@/lib/navigation'
import { API_BASE_URL } from '@/lib/constants'
import { ArrowLeft, Check, Copy, Key } from 'lucide-react'
import { toast } from 'sonner'
import { Button } from '@/components/ui/button'
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from '@/components/ui/card'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { PermissionGuard } from '@/components/permission-guard'
import type { KnowledgeBase } from '@/lib/api'

interface KbApiAccessContentProps {
  knowledgeBase: KnowledgeBase
  backHref: string
  onCreateKey: () => void
}

function CodeBlock({ code }: { code: string }) {
  const t = useTranslations('knowledgeBases')
  const commonT = useTranslations('common')
  const [copied, setCopied] = React.useState(false)

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(code)
      setCopied(true)
      toast.success(commonT('copiedToClipboard'))
      setTimeout(() => setCopied(false), 2000)
    } catch {
      toast.error(t('apiCopyFailed'))
    }
  }

  return (
    <div className="relative">
      <pre className="overflow-x-auto rounded-lg bg-muted p-4 pr-12 text-xs font-mono">
        <code>{code}</code>
      </pre>
      <Button
        type="button"
        variant="ghost"
        size="icon"
        className="absolute right-2 top-2 h-7 w-7"
        onClick={handleCopy}
        aria-label={commonT('copy')}
      >
        {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
      </Button>
    </div>
  )
}

export function KbApiAccessContent({
  knowledgeBase,
  backHref,
  onCreateKey,
}: KbApiAccessContentProps) {
  const t = useTranslations('knowledgeBases')
  const router = useRouter()
  const [origin, setOrigin] = React.useState('')

  React.useEffect(() => setOrigin(window.location.origin), [])

  const endpoint = `${origin}${API_BASE_URL}/knowledge-bases/${knowledgeBase.id}/retrieve`

  const curlSample = `curl -X POST "${endpoint}" \\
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

  const responseSample = `{
  "code": 0,
  "msg": "Search completed",
  "data": {
    "results": [
      {
        "chunk_id": "…",
        "document_id": "…",
        "document_name": "Handbook.pdf",
        "content": "Open Settings → Security to reset your password.",
        "score": 0.87
      }
    ],
    "total": 1
  }
}`

  return (
    <div className="flex flex-col gap-6">
      <div className="flex items-start justify-between gap-4">
        <div className="flex items-center gap-4">
          <Button variant="ghost" size="icon" onClick={() => router.push(backHref)}>
            <ArrowLeft className="h-4 w-4" />
          </Button>
          <div>
            <h1 className="text-2xl font-bold">{t('apiAccessTitle')}</h1>
            <p className="text-sm text-muted-foreground">
              {knowledgeBase.name} · {t('apiAccessDescription')}
            </p>
          </div>
        </div>
        <PermissionGuard permission="apikey:create">
          <Button onClick={onCreateKey} data-testid="kb-api-create-key">
            <Key className="mr-2 h-4 w-4" />
            {t('apiCreateKey')}
          </Button>
        </PermissionGuard>
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('apiEndpoint')}</CardTitle>
          <CardDescription>{t('apiEndpointDescription')}</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-3">
          <code className="block break-all rounded-lg bg-muted px-3 py-2 text-xs font-mono">
            POST {endpoint}
          </code>
          <code className="block break-all rounded-lg bg-muted px-3 py-2 text-xs font-mono">
            Authorization: Bearer clou_...
          </code>
          <p className="text-xs text-muted-foreground">{t('apiAuthHint')}</p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('apiRequestExample')}</CardTitle>
          <CardDescription>{t('apiRequestDescription')}</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-col gap-4">
          <CodeBlock code={curlSample} />
          <CodeBlock code={pythonSample} />
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">{t('apiResponseExample')}</CardTitle>
          <CardDescription>{t('apiResponseDescription')}</CardDescription>
        </CardHeader>
        <CardContent>
          <CodeBlock code={responseSample} />
        </CardContent>
      </Card>

      <Alert>
        <AlertTitle>{t('apiSecurityTitle')}</AlertTitle>
        <AlertDescription className="text-xs">{t('apiSecurityNote')}</AlertDescription>
      </Alert>
    </div>
  )
}
