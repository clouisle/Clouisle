import { describe, expect, it } from 'bun:test'

import type { ImMessage } from '@/lib/api/im'
import {
  documentMentionInfo,
  documentMentionTarget,
  resolveMessagePresentation,
  teamNoticeContext,
  teamNoticeText,
} from './message-presentation'

type PresentationInput = Pick<
  ImMessage,
  'msg_type' | 'payload' | 'sender_id' | 'attachment'
>

function message(overrides: Partial<PresentationInput>): PresentationInput {
  return {
    msg_type: 'system_notice',
    payload: null,
    sender_id: null,
    attachment: null,
    ...overrides,
  }
}

const PROJECT_ID = '11111111-1111-4111-8111-111111111111'
const DOCUMENT_ID = '22222222-2222-4222-8222-222222222222'
const MENTION_ID = '33333333-3333-4333-8333-333333333333'
const TEAM_ID = '44444444-4444-4444-8444-444444444444'
const ACTOR_ID = '55555555-5555-4555-8555-555555555555'

describe('resolveMessagePresentation', () => {
  it('uses explicit action cards from presentation metadata', () => {
    for (const cardType of ['workflow_pause', 'tool_approval', 'document_mention'] as const) {
      expect(
        resolveMessagePresentation(
          message({
            msg_type: 'card',
            payload: {
              presentation: { kind: 'action', card_type: cardType, version: 1 },
            },
          }),
        ),
      ).toEqual({ kind: 'action', cardType })
    }
  })

  it('honors explicit markdown without inferring legacy card fields', () => {
    expect(
      resolveMessagePresentation(
        message({
          payload: {
            type: 'colsland.document_mention',
            data: {
              project_id: PROJECT_ID,
              document_id: DOCUMENT_ID,
              mention_id: MENTION_ID,
            },
            presentation: { kind: 'markdown', version: 1 },
          },
        }),
      ),
    ).toEqual({ kind: 'markdown' })
  })

  it('resolves team-context notifications as team notice cards', () => {
    const teamData = {
      team_id: TEAM_ID,
      team_name: 'Research Team',
    }
    expect(
      resolveMessagePresentation(
        message({
          payload: {
            presentation: {
              kind: 'card',
              card_type: 'team_notice',
              version: 1,
            },
            team_id: TEAM_ID,
            team_name: 'Research Team',
          },
        }),
      ),
    ).toEqual({ kind: 'card', cardType: 'team_notice' })

    // Messages delivered before the team-card protocol existed still upgrade.
    expect(
      resolveMessagePresentation(
        message({
          payload: {
            presentation: { kind: 'markdown', version: 1 },
            ...teamData,
            data: teamData,
          },
        }),
      ),
    ).toEqual({ kind: 'card', cardType: 'team_notice' })

    expect(
      resolveMessagePresentation(
        message({
          msg_type: 'system_notice',
          payload: {
            type: 'team.member_added',
            data: teamData,
          },
        }),
      ),
    ).toEqual({ kind: 'card', cardType: 'team_notice' })

    // Action cards keep precedence when they also carry team context.
    expect(
      resolveMessagePresentation(
        message({
          msg_type: 'card',
          payload: {
            presentation: {
              kind: 'action',
              card_type: 'tool_approval',
              version: 1,
            },
            ...teamData,
            data: teamData,
          },
        }),
      ),
    ).toEqual({ kind: 'action', cardType: 'tool_approval' })

    // User-sent messages or payloads without a team name never become cards.
    expect(
      resolveMessagePresentation(
        message({
          sender_id: 'user-1',
          payload: {
            presentation: {
              kind: 'card',
              card_type: 'team_notice',
              version: 1,
            },
            ...teamData,
          },
        }),
      ),
    ).toEqual({ kind: 'markdown' })
    expect(
      resolveMessagePresentation(
        message({
          payload: { presentation: { kind: 'markdown', version: 1 }, team_id: TEAM_ID },
        }),
      ),
    ).toEqual({ kind: 'markdown' })
  })

  it('falls back to markdown for unsupported or corrupt explicit cards', () => {
    for (const presentation of [
      { kind: 'action', card_type: 'future_card', version: 1 },
      { kind: 'action', card_type: 'tool_approval', version: 2 },
      { kind: 'unknown', version: 1 },
      null,
    ]) {
      expect(
        resolveMessagePresentation(
          message({ msg_type: 'card', payload: { presentation } }),
        ),
      ).toEqual({ kind: 'markdown' })
    }
  })

  it('never lets user-sent messages opt into action cards', () => {
    expect(
      resolveMessagePresentation(
        message({
          msg_type: 'card',
          sender_id: 'user-1',
          payload: {
            presentation: {
              kind: 'action',
              card_type: 'tool_approval',
              version: 1,
            },
          },
        }),
      ),
    ).toEqual({ kind: 'markdown' })
  })

  it('honors explicit markdown and attachment for direct messages', () => {
    expect(
      resolveMessagePresentation(
        message({
          msg_type: 'text',
          sender_id: 'user-1',
          payload: {
            presentation: { kind: 'markdown', version: 1 },
          },
        }),
      ),
    ).toEqual({ kind: 'markdown' })

    expect(
      resolveMessagePresentation(
        message({
          msg_type: 'file',
          sender_id: 'user-1',
          attachment: {
            asset_id: 'asset-1',
            filename: 'demo.png',
            size: 1,
            content_type: 'image/png',
            url: '/upload/files/im/demo.png',
          },
          payload: {
            presentation: { kind: 'attachment', version: 1 },
          },
        }),
      ),
    ).toEqual({ kind: 'attachment' })
  })

  it('keeps legacy inference for old document mention and approval messages', () => {
    expect(
      resolveMessagePresentation(
        message({
          payload: {
            type: 'colsland.document_mention',
            data: {
              project_id: PROJECT_ID,
              document_id: DOCUMENT_ID,
              mention_id: MENTION_ID,
            },
          },
        }),
      ),
    ).toEqual({ kind: 'action', cardType: 'document_mention' })

    expect(
      resolveMessagePresentation(
        message({
          msg_type: 'card',
          payload: { type: 'tool.approval_pending', data: {} },
        }),
      ),
    ).toEqual({ kind: 'action', cardType: 'tool_approval' })

    expect(
      resolveMessagePresentation(
        message({
          msg_type: 'card',
          payload: {
            type: 'workflow.pause_pending',
            data: {
              pause_request_id: 'pause-1',
              workflow_id: 'workflow-1',
              run_id: 'run-1',
            },
          },
        }),
      ),
    ).toEqual({ kind: 'action', cardType: 'workflow_pause' })

    expect(
      resolveMessagePresentation(
        message({
          msg_type: 'card',
          payload: { pauseRequestId: 'pause-2', workflowId: 'wf-2', runId: 'run-2' },
        }),
      ),
    ).toEqual({ kind: 'action', cardType: 'workflow_pause' })

    expect(
      resolveMessagePresentation(
        message({
          msg_type: 'card',
          payload: { pause_request_id: 'pause-3' },
        }),
      ),
    ).toEqual({ kind: 'markdown' })

    expect(
      resolveMessagePresentation(
        message({
          msg_type: 'card',
          payload: { type: 'future.card' },
        }),
      ),
    ).toEqual({ kind: 'markdown' })

    expect(
      resolveMessagePresentation(
        message({
          msg_type: 'system_notice',
          payload: { type: 'team.member_added' },
        }),
      ),
    ).toEqual({ kind: 'markdown' })
  })

  it('treats both direct text variants as markdown and files as attachments', () => {
    for (const msgType of ['text', 'markdown'] as const) {
      expect(
        resolveMessagePresentation(
          message({ msg_type: msgType, sender_id: 'user-1' }),
        ),
      ).toEqual({ kind: 'markdown' })
    }
    expect(
      resolveMessagePresentation(
        message({
          msg_type: 'file',
          sender_id: 'user-1',
          attachment: {
            asset_id: 'asset-1',
            filename: 'demo.png',
            size: 1,
            content_type: 'image/png',
            url: '/upload/files/im/demo.png',
          },
        }),
      ),
    ).toEqual({ kind: 'attachment' })
  })
})

describe('documentMentionTarget', () => {
  it('parses structured ids and ignores link_url', () => {
    expect(
      documentMentionTarget({
        type: 'colsland.document_mention',
        link_url: '/colsland/projects/attacker/documents/attacker',
        data: {
          project_id: PROJECT_ID,
          document_id: DOCUMENT_ID,
          mention_id: MENTION_ID,
        },
      }),
    ).toEqual({ projectId: PROJECT_ID, documentId: DOCUMENT_ID, mentionId: MENTION_ID })
  })

  it('reads display metadata only from payload data', () => {
    const info = documentMentionInfo({
      type: 'colsland.document_mention',
      data: {
        project_id: PROJECT_ID,
        document_id: DOCUMENT_ID,
        mention_id: MENTION_ID,
        actor_id: ACTOR_ID,
        actor_username: 'alice',
        team_id: TEAM_ID,
        team_name: 'Research Team',
        project_name: 'Project',
        document_title: 'Spec',
        excerpt: 'quoted text',
      },
    })
    expect(info?.teamName).toBe('Research Team')
    expect(info?.actorName).toBe('alice')

    expect(
      documentMentionInfo({
        type: 'colsland.document_mention',
        data: {
          project_id: PROJECT_ID,
          document_id: DOCUMENT_ID,
          mention_id: MENTION_ID,
        },
      }),
    ).toBeNull()
  })
})

describe('team notice helpers', () => {
  it('reads team context from top-level or data fields', () => {
    expect(
      teamNoticeContext({
        team_id: TEAM_ID,
        team_name: 'Research Team',
      }),
    ).toEqual({ teamId: TEAM_ID, teamName: 'Research Team' })
    expect(
      teamNoticeContext({
        data: { team_id: TEAM_ID, team_name: ' Research Team ' },
      }),
    ).toEqual({ teamId: TEAM_ID, teamName: 'Research Team' })
    expect(teamNoticeContext({ data: { team_id: TEAM_ID } })).toBeNull()
    expect(teamNoticeContext({ team_name: 'Team', team_id: '  ' })).toEqual({
      teamId: null,
      teamName: 'Team',
    })
  })

  it('prefers structured title/body and strips a legacy team prefix', () => {
    expect(
      teamNoticeText(
        {
          payload: {
            title: '[Research Team] New member joined',
            body: '**bob** has joined.',
          },
          content: '**ignored**',
        },
        'Research Team',
      ),
    ).toEqual({
      title: 'New member joined',
      body: '**bob** has joined.',
    })

    expect(
      teamNoticeText(
        {
          payload: {
            title: 'New member joined',
            body: '',
          },
          content: '**New member joined**\n\n**bob** has joined.',
        },
        'Research Team',
      ),
    ).toEqual({
      title: 'New member joined',
      body: '**bob** has joined.',
    })
  })

  it('parses legacy markdown content when structured fields are missing', () => {
    expect(
      teamNoticeText(
        {
          payload: null,
          content:
            '**[Research Team] New member joined**\n\n**bob** has joined the team.',
        },
        'Research Team',
      ),
    ).toEqual({
      title: 'New member joined',
      body: '**bob** has joined the team.',
    })
    expect(
      teamNoticeText(
        { payload: null, content: 'Plain notification text' },
        'Research Team',
      ),
    ).toEqual({ title: '', body: 'Plain notification text' })
  })
})
