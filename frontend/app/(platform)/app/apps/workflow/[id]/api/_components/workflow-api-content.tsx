'use client'

import { API_BASE_URL, UPLOAD_FILES_PATH } from '@/lib/constants'
import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { Key, AlertCircle } from 'lucide-react'
import { Button } from '@/components/ui/button'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { PermissionGuard } from '@/components/permission-guard'
import type { Workflow } from '@/lib/api/workflows'
import { ApiDocLayout } from '@/components/api-doc-layout'
import { ApiEndpointDoc } from '@/components/api-endpoint-doc'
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
  const webhookUrl = workflow.webhook_token
    ? `${apiBaseUrl}/workflows/webhook/${workflow.webhook_token}`
    : ''
  const uploadUrl = `${webhookUrl}/upload/file`

  const curlCommand = webhookUrl ? `curl -X POST "${webhookUrl}" \\
  -H "Authorization: Bearer YOUR_API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '${JSON.stringify(sampleInputs)}'` : ''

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

  const pythonStreamCode = `import requests

# After triggering workflow
run_id = result["data"]["run_id"]
stream_url = f"${apiBaseUrl}/workflows/runs/{run_id}/stream"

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

        if current_event in ['workflow_complete', 'workflow_error']:
            break`

  const javascriptStreamCode = `// After triggering workflow
const { run_id } = result.data;
const streamUrl = \`${apiBaseUrl}/workflows/runs/\${run_id}/stream\`;

const eventSource = new EventSource(streamUrl);

eventSource.addEventListener('workflow_start', (e) => {
  console.log('Workflow started:', JSON.parse(e.data));
});

eventSource.addEventListener('token', (e) => {
  console.log('Token:', JSON.parse(e.data).data.token);
});

eventSource.addEventListener('node_complete', (e) => {
  console.log('Node completed:', JSON.parse(e.data));
});

eventSource.addEventListener('workflow_complete', (e) => {
  console.log('Workflow completed:', JSON.parse(e.data));
  eventSource.close();
});

eventSource.addEventListener('workflow_error', (e) => {
  console.error('Workflow error:', JSON.parse(e.data));
  eventSource.close();
});

eventSource.onerror = () => eventSource.close();`

  const streamEventSample = `event: workflow_start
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
data: {"event":"workflow_complete","data":{"outputs":{"result":"Hello World"},"duration_ms":3000},"node_id":null,"timestamp":"2026-03-06T10:00:05","sequence":6}`

  const labels = {
    parameter: t('parameter'),
    type: t('type'),
    required: t('required'),
    description: t('paramDescription'),
    yes: t('yes'),
    no: t('no'),
  }

  const streamNotes = [
    t('eventWorkflowStart'),
    t('eventWorkflowWaiting'),
    t('eventWorkflowComplete'),
    t('eventWorkflowError'),
    t('eventNodeStart'),
    t('eventNodeComplete'),
    t('eventNodeError'),
    t('eventNodeSkip'),
    t('eventToken'),
    t('eventOutput'),
  ]

  const endpoints = [
    {
      group: t('navWorkflow'),
      method: 'POST' as const,
      url: webhookUrl,
      title: t('epTrigger'),
      description: t('endpointDescription'),
      auth: t('authDescription'),
      bodyFields: [
        { name: '{root}', type: 'object', required: true, description: t('inputsDescription') },
        ...(workflow.variables || []).map(variable => ({
          name: variable.name,
          type: variable.type,
          required: variable.required,
          description: variable.description || '-',
        })),
      ],
      examples: [
        { label: 'cURL', code: curlCommand, language: 'bash' },
        { label: 'Python', code: pythonCode, language: 'python' },
        { label: 'JavaScript', code: javascriptCode, language: 'javascript' },
        { label: 'JSON', code: JSON.stringify(sampleInputs, null, 2), language: 'json' },
      ],
      response: JSON.stringify({
        code: 0,
        data: {
          run_id: '550e8400-e29b-41d4-a716-446655440000',
          status: 'pending',
          stream_url: `${API_BASE_URL}/workflows/runs/{run_id}/stream`,
        },
        msg: 'workflow_triggered',
      }, null, 2),
      notes: [t('requestBodyTopLevelNote'), t('triggerFileInputs'), t('responseDescription')],
    },
    {
      group: t('navWorkflow'),
      method: 'POST' as const,
      url: uploadUrl,
      title: t('epUpload'),
      description: t('uploadDescription'),
      auth: t('authDescription'),
      bodyFields: [
        { name: 'file', type: 'binary', required: true, description: doc('apiDoc.multipartFile') },
      ],
      request: `curl --fail-with-body -sS '${uploadUrl}' \\
  -H "Authorization: Bearer $API_KEY" -F 'file=@./report.pdf'`,
      response: JSON.stringify({
        code: 0,
        data: {
          asset_id: '550e8400-e29b-41d4-a716-446655440000',
          url: `${UPLOAD_FILES_PATH}workflow-attachments/2026/12/report.pdf`,
          filename: 'report.pdf',
          original_name: 'report.pdf',
          size: 1024,
          content_type: 'application/pdf',
        },
      }, null, 2),
      notes: [t('uploadResponseHint'), t('uploadTriggerHint'), t('uploadMultipleHint')],
    },
    {
      group: t('navWorkflow'),
      method: 'GET' as const,
      url: `${apiBaseUrl}/workflows/runs/{run_id}/stream`,
      title: t('epStream'),
      description: t('sseStreamDescription'),
      auth: t('authDescription'),
      pathParams: [
        { name: 'run_id', type: 'uuid', required: true, description: doc('apiDoc.runId') },
      ],
      queryParams: [
        { name: 'from_sequence', type: 'integer', required: false, description: t('fromSequenceDescription') },
      ],
      examples: [
        { label: 'Python', code: pythonStreamCode, language: 'python' },
        { label: 'JavaScript', code: javascriptStreamCode, language: 'javascript' },
      ],
      response: streamEventSample,
      notes: streamNotes,
    },
    {
      group: t('navWorkflow'),
      method: 'GET' as const,
      url: `${apiBaseUrl}/workflows/{workflow_id}/runs/{run_id}/pause-request`,
      title: t('epPauseRequest'),
      description: t('pauseNodeDescription'),
      auth: t('pauseAuthDescription'),
      pathParams: [
        { name: 'workflow_id', type: 'uuid', required: true, description: doc('apiDoc.workflowId') },
        { name: 'run_id', type: 'uuid', required: true, description: doc('apiDoc.workflowRunId') },
      ],
      response: JSON.stringify({
        code: 0,
        data: {
          pause_request: {
            id: 'pause-request-id',
            node_id: 'pause_node_1',
            node_name: 'Pause',
            mode: 'variables',
            title: '请上传资料',
            description: '请上传合同与报价单',
            input_variables: [
              {
                name: 'contract',
                label: '合同',
                type: 'files',
                required: true,
                options: null,
                fileConfig: { maxFiles: 3, accept: ['.pdf'] },
              },
              {
                name: 'amount',
                label: '金额',
                type: 'number',
                required: false,
                default: '100',
                options: null,
                fileConfig: null,
              },
            ],
            approver_ids: ['user-id-1'],
            approver_names: ['alice'],
            require_all: false,
            approvals: [],
            already_submitted: false,
            can_submit: true,
          },
        },
      }, null, 2),
      notes: [
        t('pauseFlowStep1'),
        t('pauseFlowStep2', { run_id: '{run_id}' }),
        t('pauseFlowStep3', { run_id: '{run_id}', pause_request_id: '{pause_request_id}' }),
        t('pauseGetFieldHint'),
      ],
    },
    {
      group: t('navWorkflow'),
      method: 'POST' as const,
      url: `${apiBaseUrl}/workflows/{workflow_id}/runs/{run_id}/pause-requests/{pause_request_id}/submit`,
      title: t('epPauseSubmit'),
      description: t('pauseSubmitDescription'),
      auth: t('pauseAuthDescription'),
      pathParams: [
        { name: 'workflow_id', type: 'uuid', required: true, description: doc('apiDoc.workflowId') },
        { name: 'run_id', type: 'uuid', required: true, description: doc('apiDoc.runId') },
        { name: 'pause_request_id', type: 'uuid', required: true, description: doc('apiDoc.pauseId') },
      ],
      bodyFields: [
        { name: 'values', type: 'object', required: true, description: doc('apiDoc.inputValues') },
        { name: 'comment', type: 'string', required: false, description: doc('apiDoc.reviewNote') },
      ],
      examples: [
        {
          label: 'Python',
          code: `import requests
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

print(submit)`,
          language: 'python',
        },
      ],
      response: JSON.stringify({
        code: 0,
        data: {
          pause_request_id: 'pause-request-id',
          status: 'submitted',
        },
        msg: 'workflow_pause_submitted',
      }, null, 2),
    },
  ]

  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex shrink-0 items-center justify-between gap-4 border-b px-6 py-2.5">
        <div className="min-w-0">
          <h1 className="text-base font-medium leading-tight">{t('apiAccessTitle')}</h1>
          <p className="text-xs text-muted-foreground truncate">{t('apiAccessDescription')}</p>
        </div>
        <PermissionGuard permission="apikey:create">
          <Button className="shrink-0" onClick={() => setKeyDialogOpen(true)}>
            <Key className="mr-2 h-4 w-4" />
            {t('createApiKey')}
          </Button>
        </PermissionGuard>
      </div>

      <div className="flex min-h-0 flex-1 flex-col overflow-hidden">
        <ApiDocLayout
          label={t('endpoint')}
          methods={Object.fromEntries(endpoints.map(item => [item.title, item.method])) as Record<string, 'GET' | 'POST'>}
          groups={workflow.webhook_token ? [{ title: t('navWorkflow'), items: endpoints.map(item => item.title) }] : []}
        >
          {!workflow.webhook_token ? (
            <div className="flex h-full items-center justify-center px-6">
              <Alert variant="warning" className="w-full max-w-2xl">
                <AlertCircle className="h-4 w-4" />
                <AlertTitle>{t('noWebhookTitle')}</AlertTitle>
                <AlertDescription>{t('noWebhookDescription')}</AlertDescription>
              </Alert>
            </div>
          ) : (
            <div className="mx-auto max-w-5xl space-y-10 p-6">
              {endpoints.map(endpoint => (
                <ApiEndpointDoc key={`${endpoint.method} ${endpoint.url}`} {...endpoint} labels={labels} />
              ))}
            </div>
          )}
        </ApiDocLayout>
      </div>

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
    </div>
  )
}
