import { describe, expect, test } from 'bun:test'
import {
  deriveBotOrbState,
  extractBotActivities,
  extractBotFiles,
  getFileBadgeFormat,
  groupItemsByDate,
  isAudioFile,
  splitAssistantMarkdownBubbles,
  stripBotCitationMarkers,
} from './bot-bubbles'
import type { ChatMessage } from '@/components/chat/types'

describe('bot-bubbles helpers', () => {
  test('strips citation markers and incomplete suffixes', () => {
    expect(stripBotCitationMarkers('Hello [[cite:abc123]] world')).toBe('Hello  world')
    expect(stripBotCitationMarkers('Trailing [[citation:')).toBe('Trailing ')
    expect(stripBotCitationMarkers('Legacy \ue200cite\ue202doc1\ue200 text')).toBe('Legacy  text')
    expect(stripBotCitationMarkers('Plain text')).toBe('Plain text')
  })

  test('splits markdown paragraphs into separate bubbles while keeping code and math intact', () => {
    const input = [
      'First paragraph line 1\nFirst paragraph line 2',
      '',
      'Second paragraph',
      '',
      '```ts',
      'const a = 1',
      '',
      'const b = 2',
      '```',
      '',
      '$$',
      'x = 1',
      '',
      'y = 2',
      '$$',
      '',
      'Final note',
    ].join('\n')

    expect(splitAssistantMarkdownBubbles(input)).toEqual([
      'First paragraph line 1\nFirst paragraph line 2',
      'Second paragraph',
      '```ts\nconst a = 1\n\nconst b = 2\n```',
      '$$\nx = 1\n\ny = 2\n$$',
      'Final note',
    ])
  })

  test('returns empty array for blank content', () => {
    expect(splitAssistantMarkdownBubbles('')).toEqual([])
    expect(splitAssistantMarkdownBubbles('   \n\n  ')).toEqual([])
  })

  test('derives file badge formats and detects audio files', () => {
    expect(getFileBadgeFormat('clip.wav')).toBe('WAV')
    expect(getFileBadgeFormat('report.pdf?token=1')).toBe('PDF')
    expect(getFileBadgeFormat('download', 'audio/mpeg')).toBe('MP3')
    expect(getFileBadgeFormat('blob', 'application/json')).toBe('JSON')
    expect(getFileBadgeFormat('noext')).toBe('FILE')

    expect(isAudioFile('clip.wav')).toBe(true)
    expect(isAudioFile('clip', 'audio/ogg')).toBe(true)
    expect(isAudioFile('notes.md', 'text/markdown')).toBe(false)
  })

  test('maps runtime flags to Colsland orb states with priority', () => {
    const base = {
      isStreaming: false,
      isLoading: false,
      runStatus: null,
      hasPendingInteraction: false,
      hasError: false,
      isTyping: false,
      justFinished: false,
    }
    expect(deriveBotOrbState(base)).toBe('idle')
    expect(deriveBotOrbState({ ...base, isTyping: true })).toBe('listening')
    expect(deriveBotOrbState({ ...base, justFinished: true })).toBe('success')
    expect(deriveBotOrbState({ ...base, isLoading: true })).toBe('thinking')
    expect(deriveBotOrbState({ ...base, isStreaming: true })).toBe('working')
    expect(deriveBotOrbState({ ...base, hasPendingInteraction: true, isStreaming: true })).toBe('waiting')
    expect(deriveBotOrbState({ ...base, hasError: true, hasPendingInteraction: true })).toBe('error')
  })

  test('extracts real activities newest-first and skips plain-text replies', () => {
    const now = new Date('2026-12-22T12:00:00Z')
    const messages: ChatMessage[] = [
      {
        id: 'u-0',
        role: 'user',
        parts: [{ type: 'text', text: 'Hi there' }],
        createdAt: now,
      },
      {
        id: 'a-plain',
        role: 'assistant',
        parts: [{ type: 'text', text: 'Hello!' }],
        createdAt: now,
      },
      {
        id: 'u-1',
        role: 'user',
        parts: [{ type: 'text', text: 'Check API key expiry' }],
        createdAt: now,
      },
      {
        id: 'a-tool',
        role: 'assistant',
        parts: [
          {
            type: 'mcp-tool-call',
            toolCallId: 'tc-1',
            serverName: 'billing',
            toolName: 'check_keys',
            input: {},
            state: 'done',
          },
          { type: 'text', text: 'Verified API key status and remaining days.' },
        ],
        createdAt: now,
      },
      {
        id: 'u-2',
        role: 'user',
        parts: [{ type: 'text', text: 'Polish the voiceover' }],
        createdAt: now,
      },
      {
        id: 'a-audio',
        role: 'assistant',
        parts: [
          {
            type: 'file',
            filename: 'voice.wav',
            url: 'https://example.com/voice.wav',
            mimeType: 'audio/wav',
          },
          { type: 'text', text: 'Delivered warmer WAV output.\n\nSecond paragraph.' },
        ],
        createdAt: now,
      },
      {
        id: 'a-fail',
        role: 'assistant',
        parts: [
          {
            type: 'tool-call',
            toolCallId: 'tc-2',
            toolName: 'render_audio',
            toolDisplayName: 'Render Audio',
            input: {},
            state: 'error',
          },
        ],
        createdAt: now,
      },
    ]

    const activities = extractBotActivities(messages)
    expect(activities.map((a) => a.id)).toEqual(['a-fail', 'a-audio', 'a-tool'])
    expect(activities[0]).toMatchObject({
      status: 'failed',
      kind: 'tool',
      summary: 'Render Audio',
    })
    expect(activities[1]).toMatchObject({
      title: 'Polish the voiceover',
      status: 'completed',
      kind: 'audio',
      summary: 'Delivered warmer WAV output.',
    })
    expect(activities[2]).toMatchObject({
      title: 'Check API key expiry',
      status: 'completed',
      kind: 'tool',
      summary: 'Verified API key status and remaining days.',
    })
  })

  test('collects and deduplicates files including tool artifacts and images newest-first', () => {
    const messages: ChatMessage[] = [
      {
        id: 'u-1',
        role: 'user',
        parts: [
          {
            type: 'file',
            filename: 'brief.pdf',
            url: 'https://example.com/brief.pdf',
            mimeType: 'application/pdf',
          },
        ],
      },
      {
        id: 'a-1',
        role: 'assistant',
        parts: [
          {
            type: 'tool-result',
            toolCallId: 'tc-1',
            toolName: 'gen',
            output: {
              artifacts: [
                { filename: 'draft.wav', url: 'https://example.com/draft.wav', mime_type: 'audio/wav' },
                { filename: 'brief.pdf', url: 'https://example.com/brief.pdf' },
              ],
            },
          },
          { type: 'image', url: 'https://example.com/cover.png?v=1' },
        ],
      },
    ]

    const files = extractBotFiles(messages)
    expect(files.map((f) => f.file.filename)).toEqual(['cover.png', 'draft.wav', 'brief.pdf'])
  })

  test('groups items into today, yesterday, weekday, short date, and fallback buckets', () => {
    const now = new Date(2026, 11, 22, 15, 0, 0) // Tue Dec 22, 2026
    const items = [
      { id: '1', createdAt: new Date(2026, 11, 22, 9, 0, 0) },
      { id: '2', createdAt: new Date(2026, 11, 21, 18, 0, 0) },
      { id: '3', createdAt: new Date(2026, 11, 19, 10, 0, 0) }, // Sat (3 days ago)
      { id: '4', createdAt: new Date(2026, 10, 10, 10, 0, 0) }, // Older
      { id: '5', createdAt: undefined },
    ]

    const groups = groupItemsByDate(items, {
      locale: 'en',
      todayLabel: 'Today',
      yesterdayLabel: 'Yesterday',
      fallbackLabel: 'Earlier',
      now,
    })

    expect(groups.map((g) => g.label)).toEqual([
      'Today',
      'Yesterday',
      'Saturday',
      'Nov 10',
      'Earlier',
    ])
    expect(groups.map((g) => g.items.map((i) => i.id))).toEqual([
      ['1'],
      ['2'],
      ['3'],
      ['4'],
      ['5'],
    ])
  })
})
