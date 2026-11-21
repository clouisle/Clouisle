'use client'

import { createInlineContentSpec } from '@blocknote/core'

/**
 * Inline reference to a project agent.
 *
 * Selecting an agent in the `@` menu only inserts this reference. The Run
 * button executes the text in its block. Pasted or imported content becomes
 * plain text, so a copy-paste can never start a run.
 */
export const AGENT_MENTION_TYPE = 'agentMention'
export const AGENT_MENTION_LABEL_MAX_LENGTH = 80

export interface AgentMentionRunRequest {
  agentId: string
  mentionId: string
  label: string
}

interface AgentMentionLabels {
  run: string
  /** Accessible description of the reference, e.g. "Agent". */
  badge: string
  runContinue?: string
  switchToNew?: string
  switchToContinue?: string
}

let labels: AgentMentionLabels = {
  run: 'Run',
  badge: 'Agent',
  runContinue: 'Continue',
  switchToNew: 'New chat',
  switchToContinue: 'Continue previous',
}

/** Localize the visible chip. Called by the editor on locale changes. */
export function setAgentMentionLabels(next: AgentMentionLabels): void {
  labels = { ...labels, ...next }
}

export function getAgentMentionLabels(): AgentMentionLabels {
  return labels
}

export function agentMentionModeToggleRequest(
  target: EventTarget | null,
): { agentId: string; mentionId: string } | null {
  const element = target as HTMLElement | null
  const button = element?.closest?.<HTMLElement>('[data-agent-mention-toggle]')
  if (!button) return null
  const chip = button.closest<HTMLElement>('[data-agent-mention-id]')
  if (!chip) return null
  const agentId = chip.dataset.agentId?.trim() ?? ''
  const mentionId = chip.dataset.agentMentionId?.trim() ?? ''
  if (!agentId || !mentionId) return null
  return { agentId, mentionId }
}

/**
 * Read the Run request carried by a click inside the editor DOM.
 *
 * Returns null for anything that is not the agent chip's Run button, so a
 * caller can safely attach one delegated listener.
 */
export function agentMentionRunRequest(
  target: EventTarget | null,
): AgentMentionRunRequest | null {
  const element = target as HTMLElement | null
  const button = element?.closest?.<HTMLElement>('[data-agent-mention-run]')
  if (!button) return null
  const chip = button.closest<HTMLElement>('[data-agent-mention-id]')
  if (!chip) return null
  const agentId = chip.dataset.agentId?.trim() ?? ''
  const mentionId = chip.dataset.agentMentionId?.trim() ?? ''
  if (!agentId || !mentionId) return null
  const label =
    chip.dataset.label ||
    chip.querySelector('.colsland-agent-mention-label')?.textContent ||
    agentId
  return { agentId, mentionId, label: label.replace(/^@/, '').trim() || agentId }
}

function createAgentMentionDom(props: {
  agentId: string
  mentionId: string
  label: string
  withRun: boolean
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

  const avatar = document.createElement('span')
  avatar.className = 'colsland-agent-mention-avatar'
  avatar.setAttribute('aria-hidden', 'true')
  avatar.textContent = (Array.from(name)[0] ?? '?').toUpperCase()

  const label = document.createElement('span')
  label.className = 'colsland-agent-mention-label'
  label.textContent = text
  dom.append(avatar, label)

  if (props.withRun) {
    const button = document.createElement('button')
    button.type = 'button'
    button.className = 'colsland-agent-mention-run'
    button.dataset.agentMentionRun = 'true'
    button.contentEditable = 'false'
    // The chip sits inside an editable paragraph; never let the button take
    // part in selection or block the editor's own mouse handling.
    button.addEventListener('mousedown', event => event.preventDefault())
    button.setAttribute('aria-label', `${labels.run} ${text}`)
    button.textContent = labels.run
    dom.append(button)
  }

  dom.setAttribute(
    'aria-label',
    `${labels.badge} ${text}${props.withRun ? `, ${labels.run}` : ''}`,
  )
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
      return { dom: createAgentMentionDom({ ...props, withRun: true }) }
    },
    toExternalHTML: inlineContent => {
      const props = inlineContent.props as {
        agentId: string
        mentionId: string
        label: string
      }
      // Exported documents carry the reference as plain text, never a button.
      return { dom: createAgentMentionDom({ ...props, withRun: false }) }
    },
  },
)
