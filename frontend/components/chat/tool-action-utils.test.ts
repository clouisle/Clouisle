import { describe, expect, test } from 'bun:test'
import {
  categorizeTool,
  cleanToolDisplayName,
  findIntermediateTextPartIndexes,
  getActiveToolActions,
  getSemanticToolCallLabel,
  summarizeCompletedTraceActions,
} from './tool-action-utils'
import type { MessagePart, ToolCallPart, McpToolCallPart } from './types'

const tMock = (key: string, values?: Record<string, string | number>) => {
  if (key === 'summaryListSeparator') return ', '
  if (key === 'summaryRanCommands') return `ran ${values?.count} commands`
  if (key === 'summaryReadFiles') return `read ${values?.count} files`
  if (key === 'summaryEditedFiles') return `edited ${values?.count} files`
  if (key === 'summaryBrowsedDirs') return `listed ${values?.count} directories`
  if (key === 'summarySearchedWeb') return `searched the web ${values?.count} times`
  if (key === 'summarySearchedKb') return `searched knowledge base ${values?.count} times`
  if (key === 'summaryGeneratedMedia') return `generated ${values?.count} media items`
  if (key === 'summaryCollectedArtifacts') return `collected ${values?.count} artifacts`
  if (key === 'summaryOtherActions') return `ran ${values?.count} actions`
  if (key === 'summaryMoreActions') return `and ${values?.count} more actions`
  const suffix = values
    ? ` ${Object.entries(values).map(([k, v]) => `${k}=${v}`).join(' ')}`
    : ''
  return `${key}${suffix}`
}

describe('tool-action-utils', () => {
  test('cleanToolDisplayName formats snake_case, camelCase, and preserves CJK', () => {
    expect(cleanToolDisplayName('get_user_profile')).toBe('Get User Profile')
    expect(cleanToolDisplayName('fetchData')).toBe('Fetch Data')
    expect(cleanToolDisplayName('查询天气')).toBe('查询天气')
    expect(cleanToolDisplayName('bash', 'Terminal')).toBe('Terminal')
  })

  test('categorizeTool handles builtin, asset, and parameter-inferred tools', () => {
    expect(categorizeTool('artifact')).toBe('collecting_artifacts')
    expect(categorizeTool('read_asset')).toBe('reading_file')
    expect(categorizeTool('list_assets')).toBe('browsing_dir')
    expect(categorizeTool('materialize_asset')).toBe('editing_file')
    expect(categorizeTool('bash')).toBe('executing_command')
    expect(categorizeTool('python_eval')).toBe('running_code')
    expect(categorizeTool('write')).toBe('editing_file')
    expect(categorizeTool('read')).toBe('reading_file')
    expect(categorizeTool('web_search')).toBe('searching_web')
    expect(categorizeTool('knowledge_search')).toBe('searching_kb')
    expect(categorizeTool('generate_image')).toBe('generating_media')
    expect(categorizeTool('calculator')).toBe('calculating')
    expect(categorizeTool('custom_op', { url: 'https://example.com' })).toBe('requesting_custom')
    expect(categorizeTool('custom_op', { sql: 'SELECT 1' })).toBe('querying_custom')
    expect(categorizeTool('custom_op', { email: 'a@b.com' })).toBe('sending_custom')
    expect(categorizeTool('create_ticket')).toBe('creating_custom')
    expect(categorizeTool('send_slack')).toBe('sending_custom')
    expect(categorizeTool('api_invoke')).toBe('requesting_custom')
    expect(categorizeTool('unknown_tool')).toBe('calling_custom')
  })

  test('findIntermediateTextPartIndexes marks text before the last trace activity', () => {
    const parts: MessagePart[] = [
      { type: 'reasoning', text: 'Plan', state: 'done' },
      { type: 'text', text: 'Let me inspect the files first.', state: 'done' },
      { type: 'tool-call', toolCallId: '1', toolName: 'read', input: { path: 'a.md' }, state: 'done' },
      { type: 'tool-result', toolCallId: '1', toolName: 'read', output: 'ok' },
      { type: 'text', text: 'Now checking logs.', state: 'done' },
      { type: 'tool-call', toolCallId: '2', toolName: 'bash', input: { command: 'ls' }, state: 'done' },
      { type: 'tool-result', toolCallId: '2', toolName: 'bash', output: 'ok' },
      { type: 'text', text: 'Here is the final answer.', state: 'done' },
    ]
    const entries = parts.map((part, index) => ({ part, index }))
    expect([...findIntermediateTextPartIndexes(entries)]).toEqual([1, 4])

    const pureFinal: MessagePart[] = [
      { type: 'reasoning', text: 'Think', state: 'done' },
      { type: 'text', text: 'Only final.', state: 'done' },
    ]
    expect([...findIntermediateTextPartIndexes(pureFinal.map((part, index) => ({ part, index })))]).toEqual([])
  })

  test('getSemanticToolCallLabel extracts bash description, file ranges, searches, and artifacts', () => {
    const bashWithDesc: ToolCallPart = {
      type: 'tool-call',
      toolCallId: 'b1',
      toolName: 'bash',
      input: { command: 'rg kernel docs/', description: 'Searched for kernel version references in project' },
      state: 'done',
    }
    expect(getSemanticToolCallLabel(bashWithDesc, 'Bash', tMock)).toBe(
      'Searched for kernel version references in project',
    )

    const bashNoDesc: ToolCallPart = {
      type: 'tool-call',
      toolCallId: 'b2',
      toolName: 'bash',
      input: { command: 'git log -n 5 --oneline\necho done' },
      state: 'done',
    }
    expect(getSemanticToolCallLabel(bashNoDesc, 'Bash', tMock)).toBe(
      'stepRunCommand command=git log -n 5 --oneline',
    )

    const readRange: ToolCallPart = {
      type: 'tool-call',
      toolCallId: 'r1',
      toolName: 'read',
      input: { path: '/workspace/docs/code-sandbox.md', start_line: 140, end_line: 232 },
      state: 'done',
    }
    expect(getSemanticToolCallLabel(readRange, 'Read', tMock)).toBe(
      'stepReadFileRange file=code-sandbox.md start=140 end=232',
    )

    const readFrom: ToolCallPart = {
      type: 'tool-call',
      toolCallId: 'r2',
      toolName: 'read',
      input: { path: '/workspace/DEPLOYMENT.md', start_line: 40 },
      state: 'done',
    }
    expect(getSemanticToolCallLabel(readFrom, 'Read', tMock)).toBe(
      'stepReadFileFrom file=DEPLOYMENT.md start=40',
    )

    const readSearch: ToolCallPart = {
      type: 'tool-call',
      toolCallId: 'r3',
      toolName: 'read',
      input: { path: 'README.md', search: 'kernel' },
      state: 'done',
    }
    expect(getSemanticToolCallLabel(readSearch, 'Read', tMock)).toBe(
      'stepSearchInFile file=README.md query=kernel',
    )

    const viewSandboxImage: ToolCallPart = {
      type: 'tool-call',
      toolCallId: 'v1',
      toolName: 'view_asset',
      input: { path: '/workspace/slide06.png' },
      state: 'done',
    }
    expect(getSemanticToolCallLabel(viewSandboxImage, 'View Attachment', tMock)).toBe(
      'stepViewFile file=slide06.png',
    )

    const writeFile: ToolCallPart = {
      type: 'tool-call',
      toolCallId: 'w1',
      toolName: 'write',
      input: { path: '/workspace/script.py', content: 'print(1)' },
      state: 'done',
    }
    expect(getSemanticToolCallLabel(writeFile, 'Write', tMock)).toBe('stepWriteFile file=script.py')

    const editFile: ToolCallPart = {
      type: 'tool-call',
      toolCallId: 'e1',
      toolName: 'edit',
      input: { path: '/workspace/config.yaml', edits: [] },
      state: 'done',
    }
    expect(getSemanticToolCallLabel(editFile, 'Edit', tMock)).toBe('stepEditFile file=config.yaml')

    const listDir: ToolCallPart = {
      type: 'tool-call',
      toolCallId: 'l1',
      toolName: 'list_dir',
      input: { path: '/workspace/deploy' },
      state: 'done',
    }
    expect(getSemanticToolCallLabel(listDir, 'List Dir', tMock)).toBe('stepListDir path=/workspace/deploy')

    const fetchUrl: ToolCallPart = {
      type: 'tool-call',
      toolCallId: 'f1',
      toolName: 'fetch_url',
      input: { url: 'https://docs.example.com/guide/start' },
      state: 'done',
    }
    expect(getSemanticToolCallLabel(fetchUrl, 'Fetch', tMock)).toBe('stepFetchUrl target=docs.example.com/guide/start')

    const searchKb: ToolCallPart = {
      type: 'tool-call',
      toolCallId: 'k1',
      toolName: 'knowledge_search',
      input: { query: 'sandbox limits' },
      state: 'done',
    }
    expect(getSemanticToolCallLabel(searchKb, 'KB', tMock)).toBe('stepSearchKb query=sandbox limits')

    const artifactMulti: ToolCallPart = {
      type: 'tool-call',
      toolCallId: 'a1',
      toolName: 'artifact',
      input: { paths: [{ path: '/workspace/report.docx' }, '/workspace/chart.png'] },
      state: 'done',
    }
    expect(getSemanticToolCallLabel(artifactMulti, 'Artifact', tMock)).toBe('stepCollectArtifact target=report.docx (+1)')

    const mcpTool: McpToolCallPart = {
      type: 'mcp-tool-call',
      toolCallId: 'm1',
      serverName: 'linear',
      toolName: 'list_issues',
      input: { query: 'auth bug' },
      state: 'done',
    }
    expect(getSemanticToolCallLabel(mcpTool, 'linear/list_issues', tMock)).toBe('linear/list_issues: auth bug')

    const prefixedMcpTool: ToolCallPart = {
      type: 'tool-call',
      toolCallId: 'm2',
      toolName: 'mcp_docs_read',
      input: { path: '/workspace/README.md' },
      state: 'done',
    }
    expect(getSemanticToolCallLabel(prefixedMcpTool, 'mcp_docs_read', tMock)).toBe('mcp_docs_read: /workspace/README.md')

    const askUser: ToolCallPart = {
      type: 'tool-call',
      toolCallId: 'u1',
      toolName: 'ask_user',
      input: { question: 'Proceed?' },
      state: 'pending',
    }
    expect(getSemanticToolCallLabel(askUser, 'Ask User', tMock)).toBeNull()
  })

  test('summarizeCompletedTraceActions aggregates top buckets and overflow actions', () => {
    const parts: MessagePart[] = [
      { type: 'task', taskType: 'rag', state: 'completed', info: { count: 2 } },
      { type: 'tool-call', toolCallId: '1', toolName: 'bash', input: { command: 'a' }, state: 'done' },
      { type: 'tool-call', toolCallId: '2', toolName: 'bash', input: { command: 'b' }, state: 'done' },
      { type: 'tool-call', toolCallId: '3', toolName: 'bash', input: { command: 'c' }, state: 'done' },
      { type: 'tool-call', toolCallId: '4', toolName: 'read', input: { path: 'a.md' }, state: 'done' },
      { type: 'tool-call', toolCallId: '5', toolName: 'read', input: { path: 'b.md' }, state: 'done' },
      { type: 'tool-call', toolCallId: '6', toolName: 'edit', input: { path: 'a.md' }, state: 'done' },
      { type: 'tool-call', toolCallId: '7', toolName: 'web_search', input: { q: 'x' }, state: 'done' },
      { type: 'tool-call', toolCallId: '8', toolName: 'artifact', input: { paths: ['out.pdf'] }, state: 'done' },
      { type: 'tool-call', toolCallId: '9', toolName: 'read', input: { path: 'missing.md' }, state: 'error' },
    ]
    expect(summarizeCompletedTraceActions(parts, 0, tMock)).toBe(
      'Ran 3 commands, read 2 files, edited 1 files, and 3 more actions',
    )

    // Pure reasoning without tool calls returns null so duration-based header is kept.
    expect(
      summarizeCompletedTraceActions([{ type: 'reasoning', text: 'Thinking', state: 'done' }], 0, tMock),
    ).toBeNull()
  })

  test('getActiveToolActions returns running tools and active rag tasks', () => {
    const active = getActiveToolActions([
      { type: 'tool-call', toolCallId: '1', toolName: 'bash', input: {}, state: 'running' },
      { type: 'tool-call', toolCallId: '2', toolName: 'ask_user', input: {}, state: 'running' },
      { type: 'task', taskType: 'rag', state: 'running' },
    ])
    expect(active).toHaveLength(2)
    expect(active[0]?.category).toBe('executing_command')
    expect(active[1]?.category).toBe('searching_kb')
  })
})
