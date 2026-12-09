'use client'

import { API_BASE_URL } from '@/lib/constants'
import * as React from 'react'
import { useTranslations } from '@/lib/i18n'
import { Key, AlertCircle } from 'lucide-react'
import { Alert, AlertDescription, AlertTitle } from '@/components/ui/alert'
import { Button } from '@/components/ui/button'
import type { Agent } from '@/lib/api'
import { PermissionGuard } from '@/components/permission-guard'
import { ApiEndpointDoc } from '@/components/api-endpoint-doc'
import { ApiDocLayout } from '@/components/api-doc-layout'
import { APIKeyDialog } from '../../../../api-keys/_components/api-key-dialog'
import { ShowKeyDialog } from '../../../../api-keys/_components/show-key-dialog'

interface ApiAccessContentProps {
  agent: Agent
}

type ApiEndpointEntry = Omit<
  React.ComponentProps<typeof ApiEndpointDoc>,
  'labels' | 'children'
> & { group: string }

export function ApiAccessContent({ agent }: ApiAccessContentProps) {
  const t = useTranslations('agents.apiAccess')
  const doc = useTranslations('common')
  
  const [origin, setOrigin] = React.useState('')
  React.useEffect(() => setOrigin(window.location.origin), [])
  const [keyDialogOpen, setKeyDialogOpen] = React.useState(false)
  const [showKeyDialogOpen, setShowKeyDialogOpen] = React.useState(false)
  const [newKey, setNewKey] = React.useState<string | null>(null)
  
  const apiBaseUrl = `${origin}${API_BASE_URL}`
  const chatBase = `${apiBaseUrl}/agents/${agent.id}/chat`
  const durableExample = `export API_KEY='YOUR_API_KEY'
export API_BASE='${apiBaseUrl}'
export CHAT='${chatBase}'

run=$(curl -fsS "$CHAT/runs" \\
  -H "Authorization: Bearer $API_KEY" -H 'Content-Type: application/json' \\
  -d '{"message":"Hello"}')
RUN_ID=$(printf '%s' "$run" | jq -er '.data.run_id')
CONVERSATION_ID=$(printf '%s' "$run" | jq -er '.data.conversation_id')
STREAM_URL="$API_BASE$(printf '%s' "$run" | jq -er '.data.stream_url')"
LAST_SEQUENCE=0

curl -fsSN "$STREAM_URL?after_sequence=$LAST_SEQUENCE" \\
  -H "Authorization: Bearer $API_KEY" | tee run.sse`
  const nonStreamingExample = `curl -fsS -X POST "${chatBase}" \\
  -H "Authorization: Bearer $API_KEY" -H 'Content-Type: application/json' \\
  -d '{"message":"Hello"}' | jq '.data | {conversation_id, reply: .message.content}'`
  const answerExample = `TOOL_CALL_ID=$(sed -n 's/^data: //p' run.sse | jq -Rr \\
  'fromjson? | select(.type == "run_status" and .status == "waiting" and .pending_tool_name == "ask_user") | .pending_tool_call_id' | tail -n 1)
jq -n --arg id "$TOOL_CALL_ID" \\
  '{tool_call_id:$id,answers:{deployment_target:"cloud"},skipped:false}' | \\
  curl -fsS "$CHAT/runs/$RUN_ID/answers" -H "Authorization: Bearer $API_KEY" \\
    -H 'Content-Type: application/json' -d @-`
  const chatEndpoint = `${apiBaseUrl}/agents/${agent.id}/chat/stream`
  
  // Sample request body
  const curlCommand = `curl --no-buffer --fail-with-body -X POST "${chatEndpoint}" \\
  -H "Authorization: Bearer YOUR_API_KEY" \\
  -H "Content-Type: application/json" \\
  -H "Accept: text/event-stream" \\
  -d '${JSON.stringify({
    message: "Hello, how can you help me?",
    conversation_id: null,
    variables: {},
    images: [],
    file_urls: [],
  })}'`

  // Sample Python code
  const pythonCode = `import requests
import json

API_KEY = "YOUR_API_KEY"
AGENT_ID = "${agent.id}"

url = f"${apiBaseUrl}/agents/{AGENT_ID}/chat/stream"
headers = {
    "Authorization": f"Bearer {API_KEY}",
    "Content-Type": "application/json",
    "Accept": "text/event-stream",
}
data = {
    "message": "Hello, how can you help me?",
    "conversation_id": None,
    "variables": {},
    "images": [],
    "file_urls": [],
}

with requests.post(url, headers=headers, json=data, stream=True, timeout=(10, 90)) as response:
    response.raise_for_status()
    terminal = False
    for line in response.iter_lines():
        # Clouisle emits one JSON data line per SSE frame.
        if not line.startswith(b'data: '):
            continue
        event = json.loads(line[6:])
        print(event)
        if event['type'] == 'run_end':
            terminal = True
            if event['status'] != 'completed':
                raise RuntimeError(f"Agent run ended: {event['status']}")
            break
    if not terminal:
        raise RuntimeError('Stream disconnected before run_end')`

  // Sample JavaScript code
  const javascriptCode = `const API_KEY = "YOUR_API_KEY";
const AGENT_ID = "${agent.id}";

const response = await fetch(
  \`${apiBaseUrl}/agents/\${AGENT_ID}/chat/stream\`,
  {
    method: "POST",
    headers: {
      "Authorization": \`Bearer \${API_KEY}\`,
      "Content-Type": "application/json",
      "Accept": "text/event-stream",
    },
    body: JSON.stringify({
      message: "Hello, how can you help me?",
      conversation_id: null,
      variables: {},
      images: [],
      file_urls: [],
    }),
  }
);

if (!response.ok) throw new Error(\`HTTP \${response.status}: \${await response.text()}\`);
if (!response.body) throw new Error("Missing SSE response body");

let buffer = "";
let terminal = false;
for await (const text of response.body.pipeThrough(new TextDecoderStream())) {
  buffer += text;
  let boundary;
  while ((boundary = /\\r?\\n\\r?\\n/.exec(buffer))) {
    const frame = buffer.slice(0, boundary.index);
    buffer = buffer.slice(boundary.index + boundary[0].length);
    const data = frame.split(/\\r?\\n/)
      .filter(line => line.startsWith("data:"))
      .map(line => line.slice(5).replace(/^ /, ""))
      .join("\\n");
    if (!data) continue; // Heartbeat comment.
    const event = JSON.parse(data);
    console.log(event);
    if (event.type === "run_end") {
      terminal = true;
      if (event.status !== "completed") throw new Error(\`Agent run ended: \${event.status}\`);
      break;
    }
  }
  if (terminal) break;
}
if (!terminal) throw new Error("Stream disconnected before run_end");`

  // SSE events description
  const sseEvents = [
    { event: 'message_start', description: t('events.messageStart') },
    { event: 'rag_start', description: t('events.ragStart') },
    { event: 'rag_context', description: t('events.ragContext') },
    { event: 'reasoning_start', description: t('events.reasoningStart') },
    { event: 'reasoning_delta', description: t('events.reasoningDelta') },
    { event: 'reasoning_end', description: t('events.reasoningEnd') },
    { event: 'content_delta', description: t('events.contentDelta') },
    { event: 'tool_call', description: t('events.toolCall') },
    { event: 'tool_result', description: t('events.toolResult') },
    { event: 'media_result', description: t('events.mediaResult') },
    { event: 'compression_start', description: t('events.compressionStart') },
    { event: 'compression_end', description: t('events.compressionEnd') },
    { event: 'output_truncated', description: t('events.outputTruncated') },
    { event: 'iteration_cap_reached', description: t('events.iterationCapReached') },
    { event: 'message_end', description: t('events.messageEnd') },
  ]

  // Run lifecycle events
  const runEvents = [
    { event: 'run_start', description: t('events.runStart') },
    { event: 'run_status', description: t('events.runStatus') },
    { event: 'input_accepted', description: t('events.inputAccepted') },
    { event: 'run_end', description: t('events.runEnd') },
  ]

  // Answer endpoint
  const sampleApprovalResponse = JSON.stringify({
    code: 0,
    data: {
      decision: {
        id: "9c1f3a52-7d4e-4f18-b2a6-0e5c9d7b1f23",
        request_id: "5a7d2e91-0c3b-4a68-8f14-6b9e2d7c4a10",
        execution_id: "9f1c2a7e-4b8d-4c61-9a30-2f5b8e1d7c44",
        decision: "approve",
        decided_by_id: "0d9e4c61-2b7a-4f35-9c8d-1e6a3b5f7d20",
        reason: "checked the order id",
        created_at: "2026-10-28T12:00:00Z",
      },
      execution_status: "ready",
      remaining_approvals: 0,
    },
    msg: "success",
  }, null, 2)

  const sampleApprovalExecution = JSON.stringify({
    code: 0,
    data: {
      id: "9f1c2a7e-4b8d-4c61-9a30-2f5b8e1d7c44",
      tool_id: "0a6b1f2c-3d4e-4f50-8a91-2b3c4d5e6f70",
      operation: "mcp_delete_task",
      actor_user_id: "0d9e4c61-2b7a-4f35-9c8d-1e6a3b5f7d20",
      entrypoint: "api_key",
      entrypoint_id: "1c2d3e4f-5a6b-4c7d-8e9f-0a1b2c3d4e5f",
      run_kind: "agent",
      run_id: "6f5e4d3c-2b1a-4c9d-8e7f-6a5b4c3d2e1f",
      tool_call_id: "call-123",
      parameters_preview: { task_id: "T-42" },
      parameters_digest: "sha256:…",
      policy_hash: "sha256:…",
      status: "awaiting_approval",
      cancel_reason: null,
    },
    msg: "success",
  }, null, 2)

  const apiKeyViewSample = `EXECUTION_ID=$(sed -n 's/^data: //p' run.sse | jq -Rr \\
  'fromjson? | select(.type == "run_status" and .status == "waiting") | .pending_tool_input.execution_id // empty' | tail -n 1)
curl -fsS "$API_BASE/tool-executions/$EXECUTION_ID" \\
  -H "Authorization: Bearer $API_KEY"`

  const apiKeyDecisionSample = `curl -fsS "$API_BASE/tool-executions/$EXECUTION_ID/decision" \\
  -H "Authorization: Bearer $API_KEY" \\
  -H "Content-Type: application/json" \\
  -d '{"decision":"approve","reason":"checked the order id","idempotency_key":"decision-2026-10-28-0001"}'`

  const apiKeyResumeSample = `LAST_SEQUENCE=$(sed -n 's/^data: //p' run.sse | jq -Rn 'reduce (inputs | fromjson?) as $event (0; $event.sequence // .)')
printf '\\n' >> run.sse
curl -fsSN "$STREAM_URL?after_sequence=$LAST_SEQUENCE" \\
  -H "Authorization: Bearer $API_KEY" | tee -a run.sse`

  const labels = {
    parameter: t('parameter'), type: t('type'), required: t('required'),
    description: t('paramDescription'), yes: t('yes'), no: t('no'),
  }
  const runBody = [
    { name: 'message', type: 'string', required: true, description: t('params.message') },
    { name: 'conversation_id', type: 'string | null', required: false, description: t('params.conversationId') },
    { name: 'variables', type: 'object', required: false, description: t('params.variables') },
    { name: 'images', type: 'array', required: false, description: t('params.images') },
    { name: 'file_urls', type: 'array', required: false, description: t('params.fileUrls') },
  ]
  const endpoints: ApiEndpointEntry[] = [
    {
      group: t('navChat'), method: 'POST', url: `${chatBase}/stream`, title: t('epStreamChat'),
      description: t('endpointDescription'), auth: t('authDescription'), bodyFields: runBody,
      examples: [
        { label: 'cURL', code: curlCommand, language: 'bash' },
        { label: 'Python', code: pythonCode, language: 'python' },
        { label: 'JavaScript', code: javascriptCode, language: 'javascript' },
      ],
      response: `event: message_start\ndata: {"conversation_id":"550e8400-e29b-41d4-a716-446655440000","message_id":"..."}\n\nevent: content_delta\ndata: {"content":"Hello"}\n\nevent: message_end\ndata: {"usage":{"prompt_tokens":150,"completion_tokens":25,"total_tokens":175}}\n\nevent: run_end\ndata: {"status":"completed"}`,
      notes: [t('attachmentGuide')],
    },
    {
      group: t('navChat'), method: 'POST', url: chatBase, title: t('epChat'),
      description: t('nonStreamingGuide'), auth: t('authDescription'), bodyFields: runBody,
      request: nonStreamingExample,
      response: JSON.stringify({ code: 0, data: { conversation_id: '550e8400-e29b-41d4-a716-446655440000', message: { id: 'msg-1', role: 'assistant', content: 'Hello' }, usage: { prompt: 150, completion: 25, total: 175 } } }, null, 2),
    },
    {
      group: t('navChat'), method: 'POST', url: `${chatBase}/runs`, title: t('epCreateRun'),
      description: t('durableGuide'), auth: t('authDescription'), bodyFields: runBody,
      request: durableExample,
      response: JSON.stringify({ code: 0, data: { run_id: '7c1f0e9a-90f9-4f9c-9f0e-0f1d2c3b4a59', conversation_id: '550e8400-e29b-41d4-a716-446655440000', user_message_id: '4f0f2c3d-1e2a-4b3c-8d9e-0a1b2c3d4e5f', status: 'queued', stream_url: '/agents/AGENT_ID/chat/runs/RUN_ID/stream' } }, null, 2),
    },
    {
      group: t('navChat'), method: 'GET', url: `${chatBase}/runs/{run_id}`, title: t('epRunStatus'),
      description: t('descRunStatus'), auth: t('authDescription'),
      pathParams: [{ name: 'run_id', type: 'uuid', required: true, description: doc('apiDoc.runIdCreated') }],
      response: JSON.stringify({ code: 0, data: { id: 'RUN_ID', agent_id: 'AGENT_ID', conversation_id: 'CONVERSATION_ID', mode: 'send', status: 'waiting', pending_tool_call_id: 'call-123', pending_tool_name: 'mcp_delete_task', pending_tool_input: { interaction_kind: 'tool_approval', execution_id: 'EXECUTION_ID' } } }, null, 2),
    },
    {
      group: t('navChat'), method: 'GET', url: `${chatBase}/runs/{run_id}/events`, title: t('epRunEvents'),
      description: t('descRunEvents'), auth: t('authDescription'),
      pathParams: [{ name: 'run_id', type: 'uuid', required: true, description: doc('apiDoc.runId') }],
      queryParams: [{ name: 'after_sequence', type: 'integer', required: false, description: doc('apiDoc.replaySequence') }],
      response: JSON.stringify({ code: 0, data: [{ run_id: 'RUN_ID', sequence: 4, timestamp: '2026-12-01T10:00:04Z', type: 'run_status', payload: { status: 'running' } }] }, null, 2),
    },
    {
      group: t('navChat'), method: 'GET', url: `${chatBase}/runs/{run_id}/stream`, title: t('epRunStream'),
      description: t('sseDescription'), auth: t('authDescription'),
      pathParams: [{ name: 'run_id', type: 'uuid', required: true, description: doc('apiDoc.runId') }],
      queryParams: [{ name: 'after_sequence', type: 'integer', required: false, description: t('resumeSequenceDescription') }],
      request: apiKeyResumeSample,
      response: `event: run_status\ndata: {"status":"waiting","pending_tool_call_id":"call-123","pending_tool_name":"mcp_delete_task","pending_tool_input":{"interaction_kind":"tool_approval","execution_id":"EXECUTION_ID"}}\n\nevent: run_end\ndata: {"status":"completed"}`,
    },
    {
      group: t('navChat'), method: 'POST', url: `${chatBase}/runs/{run_id}/inputs`, title: t('epRunInputs'),
      description: t('descRunInputs'), auth: t('authDescription'),
      pathParams: [{ name: 'run_id', type: 'uuid', required: true, description: doc('apiDoc.runId') }],
      bodyFields: [
        { name: 'delivery', type: 'string', required: false, description: doc('apiDoc.deliveryMode') },
        { name: 'content', type: 'string', required: false, description: doc('apiDoc.inputText') },
        { name: 'attachments', type: 'array', required: false, description: doc('apiDoc.attachmentMetadata') },
        { name: 'request_id', type: 'string', required: false, description: doc('apiDoc.idempotencyKey') },
      ],
      request: `curl -fsS -X POST "${chatBase}/runs/{run_id}/inputs" \\\n  -H "Authorization: Bearer $API_KEY" -H 'Content-Type: application/json' \\\n  -d '{"delivery":"auto","content":"Focus on the main risks","request_id":"input-1"}'`,
      response: JSON.stringify({ code: 0, data: { id: 'RUN_ID', status: 'running' } }, null, 2),
    },
    {
      group: t('navChat'), method: 'POST', url: `${chatBase}/runs/{run_id}/answers`, title: t('epRunAnswers'),
      description: t('answerDescription'), auth: t('authDescription'),
      pathParams: [{ name: 'run_id', type: 'uuid', required: true, description: doc('apiDoc.runId') }],
      bodyFields: [
        { name: 'tool_call_id', type: 'string', required: true, description: t('answerFields.toolCallId') },
        { name: 'answers', type: 'object', required: false, description: t('answerFields.answers') },
        { name: 'skipped', type: 'boolean', required: false, description: t('answerFields.skipped') },
      ],
      request: answerExample, response: JSON.stringify({ code: 0, data: { id: 'RUN_ID', status: 'running' } }, null, 2),
      notes: [t('answerNote')],
    },
    {
      group: t('navChat'), method: 'POST', url: `${chatBase}/runs/{run_id}/stop`, title: t('epRunStop'),
      description: t('descRunStop'), auth: t('authDescription'),
      pathParams: [{ name: 'run_id', type: 'uuid', required: true, description: doc('apiDoc.runId') }],
      request: `curl -fsS -X POST "${chatBase}/runs/{run_id}/stop" \\\n  -H "Authorization: Bearer $API_KEY"`,
      response: JSON.stringify({ code: 0, data: { id: 'RUN_ID', status: 'stopped' } }, null, 2),
    },
    {
      group: t('navAssets'), method: 'POST', url: `${apiBaseUrl}/agents/${agent.id}/upload/file`, title: t('epUpload'),
      description: t('descUploadFile'), auth: t('authDescription'),
      bodyFields: [{ name: 'file', type: 'binary', required: true, description: doc('apiDoc.multipartFile') }],
      request: `curl --fail-with-body -sS '${apiBaseUrl}/agents/${agent.id}/upload/file' \\\n  -H "Authorization: Bearer $API_KEY" -F 'file=@./report.pdf'`,
      response: JSON.stringify({ code: 0, data: { asset_id: '550e8400-e29b-41d4-a716-446655440000', url: '/api/v1/upload/files/agent-attachments/2026/12/report.pdf', filename: 'report.pdf', original_name: 'report.pdf', size: 1024, content_type: 'application/pdf' } }, null, 2),
    },
    {
      group: t('navApprovals'), method: 'GET', url: `${apiBaseUrl}/tool-approvals`, title: t('epApprovals'),
      description: t('approval.viewDescription'), auth: t('authDescription'),
      queryParams: [
        { name: 'page', type: 'integer', required: false, description: doc('apiDoc.pageNumber') },
        { name: 'page_size', type: 'integer', required: false, description: doc('apiDoc.pageSize') },
      ],
      response: JSON.stringify({ code: 0, data: { items: [{ id: 'REQUEST_ID', execution_id: 'EXECUTION_ID', status: 'pending' }], total: 1, page: 1, page_size: 20 } }, null, 2),
    },
    {
      group: t('navApprovals'), method: 'GET', url: `${apiBaseUrl}/tool-executions`, title: t('epExecutions'),
      description: t('approval.viewDescription'), auth: t('authDescription'),
      queryParams: [
        { name: 'page', type: 'integer', required: false, description: doc('apiDoc.pageNumber') },
        { name: 'page_size', type: 'integer', required: false, description: doc('apiDoc.pageSize') },
        { name: 'status', type: 'string', required: false, description: 'awaiting_approval | ready | running | failed | cancelled' },
        { name: 'tool_id', type: 'uuid', required: false, description: doc('apiDoc.filterTool') },
        { name: 'run_kind', type: 'string', required: false, description: 'agent | workflow' },
        { name: 'run_id', type: 'uuid', required: false, description: doc('apiDoc.filterRun') },
      ],
      response: JSON.stringify({ code: 0, data: { items: [{ id: 'EXECUTION_ID', operation: 'mcp_delete_task', status: 'awaiting_approval' }], total: 1, page: 1, page_size: 20 } }, null, 2),
    },
    {
      group: t('navApprovals'), method: 'GET', url: `${apiBaseUrl}/tool-executions/{execution_id}`, title: t('epExecution'),
      description: t('approval.viewResponseDescription'), auth: t('authDescription'),
      pathParams: [{ name: 'execution_id', type: 'uuid', required: true, description: doc('apiDoc.executionOrigin') }],
      request: apiKeyViewSample, response: sampleApprovalExecution,
    },
    {
      group: t('navApprovals'), method: 'POST', url: `${apiBaseUrl}/tool-executions/{execution_id}/decision`, title: t('epDecision'),
      description: t('approval.decisionDescription'), auth: t('authDescription'),
      pathParams: [{ name: 'execution_id', type: 'uuid', required: true, description: doc('apiDoc.executionId') }],
      bodyFields: [
        { name: 'decision', type: 'string', required: true, description: 'approve | reject' },
        { name: 'reason', type: 'string', required: false, description: doc('apiDoc.auditNote') },
        { name: 'idempotency_key', type: 'string', required: false, description: doc('apiDoc.decisionRetry') },
      ],
      request: apiKeyDecisionSample, response: sampleApprovalResponse,
      notes: [t('approval.previewNote'), t('approval.apiKeyScopeNote')],
    },
    {
      group: t('navApprovals'), method: 'POST', url: `${apiBaseUrl}/tool-approvals/{request_id}/decision`, title: t('epInboxDecision'),
      description: t('approval.decisionDescription'), auth: t('authDescription'),
      pathParams: [{ name: 'request_id', type: 'uuid', required: true, description: doc('apiDoc.approvalId') }],
      bodyFields: [
        { name: 'decision', type: 'string', required: true, description: 'approve | reject' },
        { name: 'reason', type: 'string', required: false, description: doc('apiDoc.auditNote') },
        { name: 'idempotency_key', type: 'string', required: false, description: doc('apiDoc.decisionRetry') },
      ],
      request: apiKeyDecisionSample, response: sampleApprovalResponse,
    },
  ]
  const groups = [...new Set(endpoints.map(item => item.group))].map(group => ({
    title: group, items: [...new Set(endpoints.filter(item => item.group === group).map(item => item.title))],
  }))

  return (
    <div className="flex-1 flex flex-col min-h-0">
      {/* Header */}
      <div className="border-b px-6 py-2.5 shrink-0">
        <div className="flex items-center justify-between">
          <div className="min-w-0">
            <h1 className="text-base font-medium leading-tight">{t('title')}</h1>
            <p className="text-xs text-muted-foreground truncate">{t('description')}</p>
          </div>
          <PermissionGuard permission="apikey:create">
            <Button
              variant="outline"
              size="sm"
              className="h-7 shrink-0 ml-4"
              onClick={() => setKeyDialogOpen(true)}
            >
              <Key className="mr-1.5 h-3 w-3" />
              {t('createApiKey')}
            </Button>
          </PermissionGuard>
        </div>
      </div>

      {/* Content */}
      <ApiDocLayout label={t('title')} methods={Object.fromEntries(endpoints.map(item => [item.title, item.method])) as Record<string, 'POST' | 'GET'>} groups={groups}>
        <div className="mx-auto max-w-5xl space-y-10 p-6">
          {agent.status === 'draft' && (
            <Alert variant="destructive">
              <AlertCircle className="h-4 w-4" />
              <AlertTitle>{t('draftWarningTitle')}</AlertTitle>
              <AlertDescription>{t('draftWarningDescription')}</AlertDescription>
            </Alert>
          )}
          {endpoints.map((endpoint) => (
            <ApiEndpointDoc key={`${endpoint.method} ${endpoint.url}`} {...endpoint} labels={labels}>
              {endpoint.title === t('epStreamChat') ? (
                <div className="space-y-2">
                  <h4 className="text-sm font-medium">{t('event')}</h4>
                  <div className="overflow-x-auto rounded-lg border">
                    <table className="w-full text-sm">
                      <thead className="bg-muted/50">
                        <tr>
                          <th scope="col" className="px-4 py-2 text-left font-medium">{t('event')}</th>
                          <th scope="col" className="px-4 py-2 text-left font-medium">{t('eventDescription')}</th>
                        </tr>
                      </thead>
                      <tbody>
                        {[...sseEvents, ...runEvents].map(item => (
                          <tr key={item.event} className="border-t">
                            <th scope="row" className="px-4 py-2 text-left font-normal"><code>{item.event}</code></th>
                            <td className="px-4 py-2 text-muted-foreground">{item.description}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ) : null}
              {endpoint.title === t('epStreamChat') && agent.variables && agent.variables.length > 0 ? (
                <div className="space-y-2">
                  <h4 className="text-sm font-medium">{t('agentVariables')}</h4>
                  <div className="overflow-x-auto rounded-lg border">
                    <table className="w-full text-sm">
                      <thead className="bg-muted/50">
                        <tr>
                          {[t('variableName'), t('type'), t('required'), t('displayName')].map(label => (
                            <th key={label} scope="col" className="px-4 py-2 text-left font-medium">{label}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {agent.variables.map(variable => (
                          <tr key={variable.name} className="border-t">
                            <th scope="row" className="px-4 py-2 text-left font-normal"><code>{variable.name}</code></th>
                            <td className="px-4 py-2">{variable.type}</td>
                            <td className="px-4 py-2">{variable.required ? t('yes') : t('no')}</td>
                            <td className="px-4 py-2 text-muted-foreground">{variable.label || '-'}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              ) : null}
            </ApiEndpointDoc>
          ))}
        </div>
      </ApiDocLayout>

      <APIKeyDialog
        open={keyDialogOpen}
        onOpenChange={setKeyDialogOpen}
        presetAgentId={agent.id}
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
