'use client'

import { useContext, useState, type ReactNode } from 'react'
import { ApiDocSelection } from '@/components/api-doc-layout'
import { Badge } from '@/components/ui/badge'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'

export interface ApiField {
  name: string
  type: string
  required?: boolean
  description: string
}

interface ApiEndpointDocProps {
  method: 'GET' | 'POST' | 'PATCH' | 'DELETE'
  title: string
  url: string
  description: string
  auth?: string
  pathParams?: ApiField[]
  queryParams?: ApiField[]
  bodyFields?: ApiField[]
  request?: string
  examples?: { label: string; code: string; language: string }[]
  response?: string
  notes?: string[]
  labels: { parameter: string; type: string; required: string; description: string; yes: string; no: string }
  children?: ReactNode
}

function CodeSample({ code, language }: { code: string; language: string }) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    await navigator.clipboard.writeText(code)
    setCopied(true)
    setTimeout(() => setCopied(false), 2000)
  }
  return (
    <div className="relative">
      <pre className="overflow-x-auto rounded-lg bg-muted p-4 text-sm"><code className={`language-${language}`}>{code}</code></pre>
      <button type="button" onClick={copy} className="absolute right-2 top-2 rounded border bg-background px-2 py-1 text-xs">
        {copied ? 'Copied' : 'Copy'}
      </button>
    </div>
  )
}

export const METHOD_STYLES: Record<string, string> = {
  GET: 'border-emerald-500/40 bg-emerald-500/10 text-emerald-600 dark:text-emerald-400',
  POST: 'border-sky-500/40 bg-sky-500/10 text-sky-600 dark:text-sky-400',
  PUT: 'border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-400',
  PATCH: 'border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-400',
  DELETE: 'border-red-500/40 bg-red-500/10 text-red-600 dark:text-red-400',
}

export function FieldTable({ fields, title, labels }: { fields: ApiField[]; title: string; labels: ApiEndpointDocProps['labels'] }) {
  return (
    <div className="space-y-2">
      <h4 className="text-sm font-medium">{title}</h4>
      <div className="overflow-x-auto rounded-lg border">
        <table className="w-full text-sm">
          <thead className="bg-muted/50">
            <tr>
              <th scope="col" className="px-4 py-2 text-left font-medium">{labels.parameter}</th>
              <th scope="col" className="px-4 py-2 text-left font-medium">{labels.type}</th>
              <th scope="col" className="px-4 py-2 text-left font-medium">{labels.required}</th>
              <th scope="col" className="px-4 py-2 text-left font-medium">{labels.description}</th>
            </tr>
          </thead>
          <tbody>
            {fields.map(field => (
              <tr key={field.name} className="border-t">
                <th scope="row" className="px-4 py-2 text-left font-normal"><code>{field.name}</code></th>
                <td className="px-4 py-2"><code>{field.type}</code></td>
                <td className={`px-4 py-2 ${field.required === false ? '' : 'font-medium text-destructive'}`}>{field.required === false ? labels.no : labels.yes}</td>
                <td className="px-4 py-2 text-muted-foreground">{field.description}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

export function ApiEndpointDoc({
  method, title, url, description, auth, pathParams, queryParams, bodyFields, request, examples, response, notes, labels, children,
}: ApiEndpointDocProps) {
  const selection = useContext(ApiDocSelection)
  return (
    <section hidden={selection !== null && selection !== title} className="space-y-4">
      <h3 className="text-lg font-semibold">{title}</h3>
      <div className="flex items-center gap-2">
        <Badge variant="outline" className={METHOD_STYLES[method]}>{method}</Badge>
        <code className="break-all text-sm">{url}</code>
      </div>
      <p className="text-sm text-muted-foreground">{description}</p>
      {auth && <p className="text-sm text-muted-foreground">{auth}</p>}
      {auth && <CodeSample code="Authorization: Bearer YOUR_API_KEY" language="http" />}
      {pathParams?.length ? <FieldTable fields={pathParams} title="Path parameters" labels={labels} /> : null}
      {queryParams?.length ? <FieldTable fields={queryParams} title="Query parameters" labels={labels} /> : null}
      {bodyFields?.length ? <FieldTable fields={bodyFields} title="Request body" labels={labels} /> : null}
      {examples?.length ? (
        <div className="space-y-2">
          <h4 className="text-sm font-medium">Examples</h4>
          <Tabs defaultValue={examples[0].label}>
            <TabsList>
              {examples.map(example => (
                <TabsTrigger key={example.label} value={example.label}>{example.label}</TabsTrigger>
              ))}
            </TabsList>
            {examples.map(example => (
              <TabsContent key={example.label} value={example.label} className="mt-3">
                <CodeSample code={example.code} language={example.language} />
              </TabsContent>
            ))}
          </Tabs>
        </div>
      ) : null}
      {request && (
        <div className="space-y-2">
          <h4 className="text-sm font-medium">Example request</h4>
          <CodeSample code={request} language="bash" />
        </div>
      )}
      {response && (
        <div className="space-y-2">
          <h4 className="text-sm font-medium">Example response</h4>
          <CodeSample code={response} language="json" />
        </div>
      )}
      {notes?.map(note => <p key={note} className="text-sm text-muted-foreground">{note}</p>)}
      {children}
    </section>
  )
}
