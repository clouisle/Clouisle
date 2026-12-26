'use client'

import { createInlineContentSpec } from '@blocknote/core'

/**
 * Inline reference to a project agent.
 *
 * Selecting an agent in the `@` menu inserts a clean reference chip. While the
 * block has not been executed yet, the editor attaches a bottom composer bar
 * to choose conversation mode (continue vs. new chat) and send the prompt.
 * Pasted or imported content becomes plain text, so a copy-paste can never
 * start a run.
 */
export const AGENT_MENTION_TYPE = 'agentMention'
export const AGENT_MENTION_LABEL_MAX_LENGTH = 80

export interface AgentMentionRunRequest {
  agentId: string
  mentionId: string
  label: string
}

interface AgentMentionLabels {
  /** Accessible description of the reference, e.g. "Agent". */
  badge: string
}

let labels: AgentMentionLabels = {
  badge: 'Agent',
}

/** Localize the visible chip. Called by the editor on locale changes. */
export function setAgentMentionLabels(next: AgentMentionLabels): void {
  labels = { ...labels, ...next }
}

export function getAgentMentionLabels(): AgentMentionLabels {
  return labels
}

function createAgentMentionDom(props: {
  agentId: string
  mentionId: string
  label: string
}): HTMLElement {
  const dom = document.createElement('span')
  dom.className = 'colsland-agent-mention'
  dom.contentEditable = 'false'
  dom.dataset.agentMentionId = props.mentionId
  dom.dataset.agentId = props.agentId
  dom.dataset.label = props.label

  const name = (props.label.trim() || props.agentId).slice(
    0,
    AGENT_MENTION_LABEL_MAX_LENGTH,
  )
  const text = `@${name}`

  const label = document.createElement('span')
  label.className = 'colsland-agent-mention-label'
  label.textContent = text
  dom.append(label)

  dom.setAttribute('aria-label', `${labels.badge} ${text}`)
  dom.title = text
  return dom
}

export const agentMentionInlineSpec = createInlineContentSpec(
  {
    type: AGENT_MENTION_TYPE,
    content: 'none',
    propSchema: {
      agentId: { default: '' },
      mentionId: { default: '' },
      label: { default: '' },
    },
  },
  {
    // Paste/HTML import must produce plain text: an agent reference is only
    // ever created by an explicit menu selection.
    parse: () => undefined,
    render: inlineContent => {
      const props = inlineContent.props as {
        agentId: string
        mentionId: string
        label: string
      }
      return { dom: createAgentMentionDom(props) }
    },
    toExternalHTML: inlineContent => {
      const props = inlineContent.props as {
        agentId: string
        mentionId: string
        label: string
      }
      return { dom: createAgentMentionDom(props) }
    },
  },
)
