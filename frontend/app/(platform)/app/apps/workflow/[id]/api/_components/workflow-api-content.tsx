'use client'

import { API_BASE_URL, UPLOAD_FILES_PATH } from '@/lib/constants'
import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { Key, AlertCircle } from 'lucide-react'
import { ApiDocCodeBlock as CodeBlock } from '@/components/api-doc-code-block'
import { Badge } from '@/components/ui/badge'
import { Button } from '@/components/ui/button'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import {
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from '@/components/ui/tabs'
import { PermissionGuard } from '@/components/permission-guard'
import type { Workflow } from '@/lib/api/workflows'
import { ApiDocSection as Section } from '@/components/api-doc-section'
import { ApiDocLayout } from '@/components/api-doc-layout'
import { FieldTable } from '@/components/api-endpoint-doc'
import { APIKeyDialog } from '../../../../../api-keys/_components/api-key-dialog'
import { ShowKeyDialog } from '../../../../../api-keys/_components/show-key-dialog'

interface WorkflowApiContentProps {
  workflow: Workflow
}

export function WorkflowApiContent({ workflow }: WorkflowApiContentProps) {
  const t = useTranslations('workflow.api')
  const doc = useTranslations('common')

  const [origin, setOrigin] = React.useState('')
  React.useEffect(() => setOrigin(window.location.origin), [])
  const [keyDialogOpen, setKeyDialogOpen] = React.useState(false)
  const [showKeyDialogOpen, setShowKeyDialogOpen] = React.useState(false)
  const [newKey, setNewKey] = React.useState<string | null>(null)

  const sampleInputs = workflow.variables?.reduce((acc, v) => ({
    ...acc,
    [v.name]: v.type === 'number' ? 0
      : v.type === 'files' || v.type === 'images' ? ['<data.url>']
        : v.type === 'file' || v.type === 'image' ? '<data.url>' : ""
  }), {}) || {}

  const apiBaseUrl = `${origin}${API_BASE_URL}`

  // API endpoint
  const webhookUrl = workflow.webhook_token
    ? `${apiBaseUrl}/workflows/webhook/${workflow.webhook_token}`
    : ''
  const uploadUrl = `${webhookUrl}/upload/file`

  // Sample request body
  const sampleRequestBody = JSON.stringify(sampleInputs, null, 2)

  // Sample cURL command
  const curlCommand = webhookUrl ? `curl -X POST "${webhookUrl}" \\
  -H "Authorization: Bearer YOUR_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '${JSON.stringify(sampleInputs)}'` : ''

  // Sample Python code
  const pythonCode = webhookUrl ? `import requests

API_KEY = "YOUR_API_KEY"  # API key starting with clou_

url = "${webhookUrl}"
headers = {
    "Authorization": f"Bearer {API_KEY}",
    "Content-Type": "application/json",
}
data = ${JSON.stringify(sampleInputs, null, 2)}

response = requests.post(url, headers=headers, json=data)
result = response.json()

# Get run_id and stream_url from response
if result["code"] == 0:
    run_id = result["data"]["run_id"]
    stream_url = result["data"]["stream_url"]
    print(f"Workflow triggered: {run_id}")
    print(f"Stream URL: {stream_url}")
else:
    print(f"Error: {result['msg']}")` : ''

  // Sample JavaScript code
  const javascriptCode = webhookUrl ? `const API_KEY = "YOUR_API_KEY"; // API key starting with clou_

const response = await fetch(
  "${webhookUrl}",
  {
    method: "POST",
    headers: {
      "Authorization": \`Bearer \${API_KEY}\`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(${JSON.stringify(sampleInputs, null, 2)}),
  }
);

const result = await response.json();

// Get run_id and stream_url from response
if (result.code === 0) {
  const { run_id, stream_url } = result.data;
  console.log(\`Workflow triggered: \${run_id}\`);
  console.log(\`Stream URL: \${stream_url}\`);
} else {
  console.error(\`Error: \${result.msg}\`);
}` : ''

  return (
    <>
    <ApiDocLayout label={t('endpoint')} methods={{ [t('epTrigger')]: 'POST', [t('epUpload')]: 'POST', [t('epStream')]: 'GET', [t('epPauseRequest')]: 'GET', [t('epPauseSubmit')]: 'POST' }} groups={workflow.webhook_token ? [
      { title: t('navWorkflow'), items: [t('epTrigger'), t('epUpload'), t('epStream'), t('epPauseRequest'), t('epPauseSubmit')] },
    ] : []}>
      <div className={workflow.webhook_token ? 'mx-auto max-w-5xl space-y-6 px-6 pb-20' : 'flex h-full items-center justify-center px-6 pb-20'}>
        {/* Workflow Status Alert */}
        {!workflow.webhook_token && (
          <Alert variant="warning" className="w-full max-w-5xl">
            <AlertCircle className="h-4 w-4" />
            <AlertTitle>{t('noWebhookTitle')}</AlertTitle>
            <AlertDescription>{t('noWebhookDescription')}</AlertDescription>
          </Alert>
        )}

        {workflow.webhook_token && (
          <>
            <Section title={t('epUpload')} navigable>
              <p className="mb-3 text-sm text-muted-foreground">{t('uploadDescription')}</p>
              <CodeBlock code={`curl --fail-with-body -sS '${uploadUrl}' \\
  -H "Authorization: Bearer $API_KEY" -F 'file=@./report.pdf'`} />
              <p className="text-sm">{t('uploadResponseHint')}</p>
              <CodeBlock language="json" code={JSON.stringify({
                code: 0,
                data: {
                  asset_id: '550e8400-e29b-41d4-a716-446655440000',
                  url: `${UPLOAD_FILES_PATH}workflow-attachments/2026/12/report.pdf`,
                  filename: 'report.pdf',
                  original_name: 'report.pdf',
                  size: 1024,
                  content_type: 'application/pdf',
                },
              }, null, 2)} />
              <p className="text-sm">{t('uploadTriggerHint')}</p>
              <CodeBlock code={`curl --fail-with-body -sS '${webhookUrl}' \\
  -H "Authorization: Bearer $API_KEY" -H 'Content-Type: application/json' \\
  -d '{"report":"<data.url>"}'`} />
              <p className="text-sm">{t('uploadMultipleHint')}</p>
              <CodeBlock code={'{"reports":["<first data.url>","<second data.url>"]}'} language="json" />
            </Section>

            {/* Endpoint Info */}
            <Section title={t('epTrigger')} navigable>
              <div className="flex items-center gap-2 mb-2">
                <Badge variant="secondary">POST</Badge>
                <code className="text-sm bg-muted px-2 py-1 rounded break-all">{webhookUrl}</code>
              </div>
              <p className="text-sm text-muted-foreground">{t('endpointDescription')}</p>
            </Section>

            {/* Authentication */}
            <Section title={t('epTrigger')} navigable heading={false}>
              <div className="flex items-start justify-between gap-4 mb-3">
                <p className="text-sm text-muted-foreground flex-1">{t('authDescription')}</p>
                <PermissionGuard permission="apikey:create">
                  <Button
                    variant="outline"
                    size="sm"
                    className="shrink-0"
                    onClick={() => setKeyDialogOpen(true)}
                  >
                    <Key className="h-4 w-4 mr-2" />
                    {t('createApiKey')}
                  </Button>
                </PermissionGuard>
              </div>
              <CodeBlock
                code={`Authorization: Bearer YOUR_API_KEY`}
                language="http"
              />
              <Alert className="mt-3">
                <Key className="h-4 w-4" />
                <AlertDescription className="text-sm">
                  {t('authNote')}
                </AlertDescription>
              </Alert>
            </Section>
            {/* Code Examples */}
            <Section title={t('epTrigger')} navigable heading={false}>
              <Tabs defaultValue="curl" className="w-full">
                <TabsList>
                  <TabsTrigger value="curl">{t('tabs.curl')}</TabsTrigger>
                  <TabsTrigger value="python">{t('tabs.python')}</TabsTrigger>
                  <TabsTrigger value="javascript">{t('tabs.javascript')}</TabsTrigger>
                </TabsList>
                <TabsContent value="curl" className="mt-4">
                  <CodeBlock code={curlCommand} language="bash" />
                </TabsContent>
                <TabsContent value="python" className="mt-4">
                  <CodeBlock code={pythonCode} language="python" />
                </TabsContent>
                <TabsContent value="javascript" className="mt-4">
                  <CodeBlock code={javascriptCode} language="javascript" />
                </TabsContent>
              </Tabs>
            </Section>

            {/* Request Body */}
            <Section title={t('epTrigger')} navigable heading={false}>
              <div className="space-y-4">
                <Alert>
                  <AlertCircle className="h-4 w-4" />
                  <AlertDescription className="text-sm">
                    {t('requestBodyTopLevelNote')}{' '}
                    <code className="rounded bg-muted px-1 py-0.5 text-xs">
                      {`{"query": {...}}`}
                    </code>
                  </AlertDescription>
                </Alert>

                <p className="text-sm text-muted-foreground">{t('triggerFileInputs')}</p>

                <div className="border rounded-lg overflow-hidden">
                  <table className="w-full text-sm">
                    <thead className="bg-muted/50">
                      <tr>
                        <th className="text-left px-4 py-2 font-medium">{t('parameter')}</th>
                        <th className="text-left px-4 py-2 font-medium">{t('type')}</th>
                        <th className="text-left px-4 py-2 font-medium">{t('required')}</th>
                        <th className="text-left px-4 py-2 font-medium">{t('paramDescription')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr className="border-t">
                        <td className="px-4 py-2"><code>{'{root}'}</code></td>
                        <td className="px-4 py-2">object</td>
                        <td className="px-4 py-2">{t('yes')}</td>
                        <td className="px-4 py-2 text-muted-foreground">{t('inputsDescription')}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>

                {workflow.variables && workflow.variables.length > 0 ? (
                  <>
                    <p className="text-sm font-medium">{t('inputParameters')}:</p>
                    <div className="border rounded-lg overflow-hidden">
                      <table className="w-full text-sm">
                        <thead className="bg-muted/50">
                          <tr>
                            <th className="text-left px-4 py-2 font-medium">{t('parameter')}</th>
                            <th className="text-left px-4 py-2 font-medium">{t('type')}</th>
                            <th className="text-left px-4 py-2 font-medium">{t('required')}</th>
                            <th className="text-left px-4 py-2 font-medium">{t('paramDescription')}</th>
                          </tr>
                        </thead>
                        <tbody>
                          {workflow.variables.map((variable) => (
                            <tr key={variable.name} className="border-t">
                              <td className="px-4 py-2"><code>{variable.name}</code></td>
                              <td className="px-4 py-2">{variable.type}</td>
                              <td className="px-4 py-2">{variable.required ? t('yes') : t('no')}</td>
                              <td className="px-4 py-2 text-muted-foreground">{variable.description || '-'}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <CodeBlock code={sampleRequestBody} language="json" />
                  </>
                ) : (
                  <p className="text-sm text-muted-foreground">{t('noVariables')}</p>
                )}
              </div>
            </Section>

            {/* Response Format */}
            <Section title={t('epTrigger')} navigable heading={false}>
              <p className="text-sm text-muted-foreground mb-3">{t('responseDescription')}</p>
              <div className="space-y-4">
                <div>
                  <p className="text-sm font-medium mb-2">{t('successResponse')}:</p>
                  <CodeBlock
                    code={JSON.stringify({
                      code: 0,
                      data: {
                        run_id: "550e8400-e29b-41d4-a716-446655440000",
                        status: "pending",
                        stream_url: `${API_BASE_URL}/workflows/runs/{run_id}/stream`
                      },
                      msg: "workflow_triggered"
                    }, null, 2)}
                    language="json"
                  />
                </div>

                <div className="border rounded-lg overflow-hidden">
                  <table className="w-full text-sm">
                    <thead className="bg-muted/50">
                      <tr>
                        <th className="text-left px-4 py-2 font-medium">{t('field')}</th>
                        <th className="text-left px-4 py-2 font-medium">{t('paramDescription')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      <tr className="border-t">
                        <td className="px-4 py-2"><code>code</code></td>
                        <td className="px-4 py-2 text-muted-foreground">{t('codeDescription')}</td>
                      </tr>
                      <tr className="border-t">
                        <td className="px-4 py-2"><code>data.run_id</code></td>
                        <td className="px-4 py-2 text-muted-foreground">{t('runIdDescription')}</td>
                      </tr>
                      <tr className="border-t">
                        <td className="px-4 py-2"><code>data.status</code></td>
                        <td className="px-4 py-2 text-muted-foreground">{t('statusDescription')}</td>
                      </tr>
                      <tr className="border-t">
                        <td className="px-4 py-2"><code>data.stream_url</code></td>
                        <td className="px-4 py-2 text-muted-foreground">{t('streamUrlDescription')}</td>
                      </tr>
                    </tbody>
                  </table>
                </div>

                <div>
                  <p className="text-sm font-medium mb-2">{t('errorResponse')}:</p>
                  <CodeBlock
                    code={JSON.stringify({
                      code: 2001,
                      data: null,
                      msg: "api_key_required"
                    }, null, 2)}
                    language="json"
                  />
                </div>
              </div>
            </Section>

            {/* SSE Stream */}
            <Section title={t('epStream')} navigable>
                <p className="text-sm text-muted-foreground mb-3">{t('sseStreamDescription')}</p>
                <FieldTable title={doc('apiDoc.queryParameters')} labels={{ parameter: t('parameter'), type: t('type'), required: t('required'), description: t('paramDescription'), yes: t('yes'), no: t('no') }} fields={[{ name: 'from_sequence', type: 'integer', required: false, description: t('resumeSequenceDescription') }]} />

              <div className="space-y-4">
                <div>
                  <p className="text-sm font-medium mb-2">{t('streamEndpoint')}:</p>
                  <div className="flex items-center gap-2 mb-2">
                    <Badge variant="secondary">GET</Badge>
                    <code className="text-sm bg-muted px-2 py-1 rounded break-all">
                      {apiBaseUrl}/workflows/runs/{'{run_id}'}/stream
                    </code>
                  </div>
                </div>

                <div>
                  <p className="text-sm font-medium mb-2">{t('queryParameters')}:</p>
                  <div className="border rounded-lg overflow-hidden">
                    <table className="w-full text-sm">
                      <thead className="bg-muted/50">
                        <tr>
                          <th className="text-left px-4 py-2 font-medium">{t('parameter')}</th>
                          <th className="text-left px-4 py-2 font-medium">{t('type')}</th>
                          <th className="text-left px-4 py-2 font-medium">{t('required')}</th>
                          <th className="text-left px-4 py-2 font-medium">{t('paramDescription')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr className="border-t">
                          <td className="px-4 py-2"><code>from_sequence</code></td>
                          <td className="px-4 py-2">integer</td>
                          <td className="px-4 py-2">{t('no')}</td>
                          <td className="px-4 py-2 text-muted-foreground">{t('fromSequenceDescription')}</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </div>

                <div>
                  <p className="text-sm font-medium mb-2">{t('eventTypes')}:</p>
                  <div className="border rounded-lg overflow-hidden">
                    <table className="w-full text-sm">
                      <thead className="bg-muted/50">
                        <tr>
                          <th className="text-left px-4 py-2 font-medium">{t('event')}</th>
                          <th className="text-left px-4 py-2 font-medium">{t('paramDescription')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        <tr className="border-t">
                          <td className="px-4 py-2"><code>workflow_start</code></td>
                          <td className="px-4 py-2 text-muted-foreground">{t('eventWorkflowStart')}</td>
                        </tr>
                        <tr className="border-t">
                          <td className="px-4 py-2"><code>workflow_waiting</code></td>
                          <td className="px-4 py-2 text-muted-foreground">{t('eventWorkflowWaiting')}</td>
                        </tr>
                        <tr className="border-t">
                          <td className="px-4 py-2"><code>workflow_complete</code></td>
                          <td className="px-4 py-2 text-muted-foreground">{t('eventWorkflowComplete')}</td>
                        </tr>
                        <tr className="border-t">
                          <td className="px-4 py-2"><code>workflow_error</code></td>
                          <td className="px-4 py-2 text-muted-foreground">{t('eventWorkflowError')}</td>
                        </tr>
                        <tr className="border-t">
                          <td className="px-4 py-2"><code>node_start</code></td>
                          <td className="px-4 py-2 text-muted-foreground">{t('eventNodeStart')}</td>
                        </tr>
                        <tr className="border-t">
                          <td className="px-4 py-2"><code>node_complete</code></td>
                          <td className="px-4 py-2 text-muted-foreground">{t('eventNodeComplete')}</td>
                        </tr>
                        <tr className="border-t">
                          <td className="px-4 py-2"><code>node_error</code></td>
                          <td className="px-4 py-2 text-muted-foreground">{t('eventNodeError')}</td>
                        </tr>
                        <tr className="border-t">
                          <td className="px-4 py-2"><code>node_skip</code></td>
                          <td className="px-4 py-2 text-muted-foreground">{t('eventNodeSkip')}</td>
                        </tr>
                        <tr className="border-t">
                          <td className="px-4 py-2"><code>token</code></td>
                          <td className="px-4 py-2 text-muted-foreground">{t('eventToken')}</td>
                        </tr>
                        <tr className="border-t">
                          <td className="px-4 py-2"><code>output</code></td>
                          <td className="px-4 py-2 text-muted-foreground">{t('eventOutput')}</td>
                        </tr>
                      </tbody>
                    </table>
                  </div>
                </div>

                <div>
                  <p className="text-sm font-medium mb-2">{t('eventFormat')}:</p>
                  <CodeBlock
                    code={`event: workflow_start
data: {"event":"workflow_start","data":{"workflow_id":"...","workflow_name":"...","inputs":{}},"node_id":null,"timestamp":"2026-03-06T10:00:00","sequence":1}

event: node_start
data: {"event":"node_start","data":{"node_type":"llm","node_label":"LLM Node","is_streaming":true},"node_id":"node_123","timestamp":"2026-03-06T10:00:01","sequence":2}

event: token
data: {"event":"token","data":{"token":"Hello"},"node_id":"node_123","timestamp":"2026-03-06T10:00:02","sequence":3}

event: node_complete
data: {"event":"node_complete","data":{"outputs":{"result":"Hello World"},"duration_ms":1500},"node_id":"node_123","timestamp":"2026-03-06T10:00:03","sequence":4}

event: workflow_waiting
data: {"event":"workflow_waiting","data":{"node_id":"pause_node_1"},"node_id":"pause_node_1","timestamp":"2026-03-06T10:00:04","sequence":5}

event: workflow_complete
data: {"event":"workflow_complete","data":{"outputs":{"result":"Hello World"},"duration_ms":3000},"node_id":null,"timestamp":"2026-03-06T10:00:05","sequence":6}`}
                    language="text"
                  />
                </div>

                <div>
                  <p className="text-sm font-medium mb-2">{t('pythonStreamExample')}:</p>
                  <CodeBlock
                    code={`import requests

# After triggering workflow
run_id = result["data"]["run_id"]
stream_url = f"${apiBaseUrl}/workflows/runs/{run_id}/stream"

# Connect to SSE stream
response = requests.get(stream_url, stream=True, headers={
    "Accept": "text/event-stream"
})

current_event = None
for line in response.iter_lines():
    if not line:
        continue

    line = line.decode('utf-8')

    if line.startswith('event: '):
        current_event = line[7:]
    elif line.startswith('data: '):
        import json
        data = json.loads(line[6:])
        print(f"Event: {current_event}")
        print(f"Data: {data}")

        # Check for completion
        if current_event in ['workflow_complete', 'workflow_error']:
            break`}
                    language="python"
                  />
                </div>

                <div>
                  <p className="text-sm font-medium mb-2">{t('javascriptStreamExample')}:</p>
                  <CodeBlock
                    code={`// After triggering workflow
const { run_id } = result.data;
const streamUrl = \`${apiBaseUrl}/workflows/runs/\${run_id}/stream\`;

// Connect to SSE stream
const eventSource = new EventSource(streamUrl);

// Listen to specific events
eventSource.addEventListener('workflow_start', (e) => {
  const data = JSON.parse(e.data);
  console.log('Workflow started:', data);
});

eventSource.addEventListener('token', (e) => {
  const data = JSON.parse(e.data);
  console.log('Token:', data.data.token);
});

eventSource.addEventListener('node_complete', (e) => {
  const data = JSON.parse(e.data);
  console.log('Node completed:', data);
});

eventSource.addEventListener('workflow_complete', (e) => {
  const data = JSON.parse(e.data);
  console.log('Workflow completed:', data);
  eventSource.close();
});

eventSource.addEventListener('workflow_error', (e) => {
  const data = JSON.parse(e.data);
  console.error('Workflow error:', data);
  eventSource.close();
});

eventSource.onerror = (error) => {
  console.error('SSE error:', error);
  eventSource.close();
};`}
                    language="javascript"
                  />
                </div>
              </div>
            </Section>

          <Section title={t('epPauseRequest')} navigable>
                <p className="text-sm text-muted-foreground mb-3">{t('pauseNodeDescription')}</p>
                <FieldTable title={doc('apiDoc.pathParameters')} labels={{ parameter: t('parameter'), type: t('type'), required: t('required'), description: t('paramDescription'), yes: t('yes'), no: t('no') }} fields={[
                  { name: 'workflow_id', type: 'uuid', required: true, description: doc('apiDoc.workflowId') },
                  { name: 'run_id', type: 'uuid', required: true, description: doc('apiDoc.workflowRunId') },
                ]} />

                <div className="space-y-4">
                  <div>
                    <p className="text-sm font-medium mb-2">{t('pauseFlowTitle')}:</p>
                    <ol className="list-inside list-decimal space-y-1 text-sm text-muted-foreground">
                      <li>{t('pauseFlowStep1')}</li>
                      <li>{t('pauseFlowStep2', { run_id: '{run_id}' })}</li>
                      <li>{t('pauseFlowStep3', { run_id: '{run_id}', pause_request_id: '{pause_request_id}' })}</li>
                    </ol>
                  </div>

                  <div>
                    <p className="text-sm font-medium mb-2">{t('pauseGetEndpoint')}:</p>
                    <div className="flex items-center gap-2 mb-2">
                      <Badge variant="secondary">GET</Badge>
                      <code className="text-sm bg-muted px-2 py-1 rounded break-all">
                        {apiBaseUrl}/workflows/{'{workflow_id}'}/runs/{'{run_id}'}/pause-request
                      </code>
                    </div>
                    <p className="text-sm text-muted-foreground mb-3">{t('pauseGetDescription')}</p>
                    <CodeBlock
                      code={JSON.stringify({
                        code: 0,
                        data: {
                          pause_request: {
                            id: "pause-request-id",
                            node_id: "pause_node_1",
                            node_name: "Pause",
                            mode: "variables",
                            title: "请上传资料",
                            description: "请上传合同与报价单",
                            input_variables: [
                              {
                                name: "contract",
                                label: "合同",
                                type: "files",
                                required: true,
                                options: null,
                                fileConfig: { maxFiles: 3, accept: [".pdf"] },
                              },
                              {
                                name: "amount",
                                label: "金额",
                                type: "number",
                                required: false,
                                default: "100",
                                options: null,
                                fileConfig: null,
                              },
                            ],
                            approver_ids: ["user-id-1"],
                            approver_names: ["alice"],
                            require_all: false,
                            approvals: [],
                            already_submitted: false,
                            can_submit: true,
                          }
                        },
                      }, null, 2)}
                      language="json"
                    />
                    <p className="text-sm text-muted-foreground mt-2">{t('pauseGetFieldHint')}</p>
                  </div>
                </div>
          </Section>

          <Section title={t('epPauseSubmit')} navigable>
                <div className="space-y-4">
                <FieldTable title={doc('apiDoc.pathParameters')} labels={{ parameter: t('parameter'), type: t('type'), required: t('required'), description: t('paramDescription'), yes: t('yes'), no: t('no') }} fields={[
                  { name: 'workflow_id', type: 'uuid', required: true, description: doc('apiDoc.workflowId') },
                  { name: 'run_id', type: 'uuid', required: true, description: doc('apiDoc.runId') },
                  { name: 'pause_request_id', type: 'uuid', required: true, description: doc('apiDoc.pauseId') },
                ]} />
                <FieldTable title={doc('apiDoc.requestBody')} labels={{ parameter: t('parameter'), type: t('type'), required: t('required'), description: t('paramDescription'), yes: t('yes'), no: t('no') }} fields={[
                  { name: 'values', type: 'object', required: true, description: doc('apiDoc.inputValues') },
                  { name: 'comment', type: 'string', required: false, description: doc('apiDoc.reviewNote') },
                ]} />
                  <div>
                    <p className="text-sm font-medium mb-2">{t('pauseSubmitEndpoint')}:</p>
                    <div className="flex items-center gap-2 mb-2">
                      <Badge variant="secondary">POST</Badge>
                      <code className="text-sm bg-muted px-2 py-1 rounded break-all">
                        {apiBaseUrl}/workflows/{'{workflow_id}'}/runs/{'{run_id}'}/pause-requests/{'{pause_request_id}'}/submit
                      </code>
                    </div>
                    <p className="text-sm text-muted-foreground mb-3">{t('pauseSubmitDescription')}</p>
                    <p className="text-sm font-medium mb-2">{t('pauseSubmitRequest')}:</p>
                    <CodeBlock
                      code={JSON.stringify({
                        values: {
                          contract: [`${UPLOAD_FILES_PATH}contract.pdf`],
                          amount: 100,
                        },
                        comment: "已上传合同",
                      }, null, 2)}
                      language="json"
                    />
                    <p className="text-sm font-medium mt-3 mb-2">{t('pauseSubmitResponse')}:</p>
                    <CodeBlock
                      code={JSON.stringify({
                        code: 0,
                        data: {
                          pause_request_id: "pause-request-id",
                          status: "submitted",
                        },
                        msg: "workflow_pause_submitted",
                      }, null, 2)}
                      language="json"
                    />
                  </div>

                  <div>
                    <p className="text-sm font-medium mb-2">{t('pausePythonExample')}:</p>
                    <CodeBlock
                      code={`import requests
import time

API_KEY = "YOUR_API_KEY"
headers = {"Authorization": f"Bearer {API_KEY}"}

BASE = "${apiBaseUrl}/workflows"
run_id = result["data"]["run_id"]

# 1) Run is waiting: poll for the pending pause request
while True:
    resp = requests.get(
        f"{BASE}/runs/{run_id}/pause-request", headers=headers
    ).json()
    pause_request = resp["data"]["pause_request"]
    if pause_request:
        break
    time.sleep(1)

# 2) Fill the requested variables (or decision for approval mode)
submission = {"values": {v["name"]: "" for v in pause_request["input_variables"]}}
# e.g. submission = {"values": {"contract": ["${UPLOAD_FILES_PATH}a.pdf"]}, "comment": ""}
# approval mode: submission = {"values": {"decision": "approved"}, "comment": "ok"}

submit = requests.post(
    f"{BASE}/runs/{run_id}/pause-requests/{pause_request['id']}/submit",
    headers=headers,
    json=submission,
).json()

# 3) Submitted: reconnect the SSE stream to continue receiving events
print(submit)`}
                      language="python"
                    />
                  </div>
                </div>
          </Section>

          </>
        )}
      </div>
    </ApiDocLayout>
    <APIKeyDialog
      open={keyDialogOpen}
      onOpenChange={setKeyDialogOpen}
      presetWorkflowId={workflow.id}
      onSuccess={(key) => {
        if (key) {
          setNewKey(key)
          setShowKeyDialogOpen(true)
        }
      }}
    />
    <ShowKeyDialog
      open={showKeyDialogOpen}
      onOpenChange={setShowKeyDialogOpen}
      apiKey={newKey}
    />
    </>
  )
}
