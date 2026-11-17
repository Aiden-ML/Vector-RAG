import { atom } from 'jotai';
import type { TMessage } from 'librechat-data-provider';

export interface BranchSnapshotMessage {
  messageId: string;
  text: string;
  sender: string;
  isCreatedByUser: boolean;
  createdAt?: string;
}

export interface BranchSession {
  sessionId: string;
  sourceConversationId: string;
  sourceTitle: string;
  anchorMessageId: string;
  snapshotMessages: BranchSnapshotMessage[];
}

/**
 * Ephemeral in-memory isolated branch session.
 * Never persisted: closing/exiting discards all branch turns so re-entering at
 * the same anchor message always starts fresh aligned to the original node.
 */
export const branchSessionAtom = atom<BranchSession | null>(null);

function extractMessageText(message: TMessage): string {
  if (typeof message.text === 'string' && message.text.trim().length > 0) {
    return message.text;
  }
  const content = (message as unknown as { content?: unknown }).content;
  if (Array.isArray(content)) {
    const parts: string[] = [];
    for (const part of content) {
      if (typeof part === 'string') {
        parts.push(part);
      } else if (part && typeof part === 'object') {
        const p = part as { text?: unknown; content?: unknown };
        if (typeof p.text === 'string') {
          parts.push(p.text);
        } else if (p.text && typeof (p.text as { value?: unknown }).value === 'string') {
          parts.push((p.text as { value: string }).value);
        }
      }
    }
    return parts.join('\n').trim();
  }
  return '';
}

function toSnapshot(message: TMessage): BranchSnapshotMessage {
  return {
    messageId: message.messageId,
    text: extractMessageText(message),
    sender: message.isCreatedByUser ? '我' : message.sender || 'Vector',
    isCreatedByUser: Boolean(message.isCreatedByUser),
    createdAt: message.createdAt,
  };
}

/** Recursively searches a message tree (`children`) for the exact path from root to `anchorId`. */
function findTreePath(nodes: TMessage[], anchorId: string): TMessage[] | null {
  for (const node of nodes) {
    if (node.messageId === anchorId) {
      return [node];
    }
    const children = (node as TMessage & { children?: TMessage[] }).children;
    if (Array.isArray(children) && children.length > 0) {
      const sub = findTreePath(children, anchorId);
      if (sub) {
        return [node, ...sub];
      }
    }
  }
  return null;
}

/** Flattens a flat array OR a nested `children` tree into a single deduplicated list. */
function flattenMessages(nodes: TMessage[], out: TMessage[] = [], seen = new Set<string>()): TMessage[] {
  for (const node of nodes) {
    if (!node?.messageId || seen.has(node.messageId)) {
      continue;
    }
    seen.add(node.messageId);
    out.push(node);
    const children = (node as TMessage & { children?: TMessage[] }).children;
    if (Array.isArray(children) && children.length > 0) {
      flattenMessages(children, out, seen);
    }
  }
  return out;
}

/**
 * Builds an immutable snapshot of messages from root up to and including `anchorMessageId`.
 * Supports both flat `parentMessageId` arrays and LibreChat nested `children` trees.
 */
export function buildSnapshotUpToMessage(
  messages: TMessage[] | undefined,
  anchorMessageId: string,
): BranchSnapshotMessage[] {
  if (!Array.isArray(messages) || messages.length === 0) {
    return [];
  }

  // 1. Flatten (handles both flat arrays and nested trees) and walk `parentMessageId` chain first
  const flat = flattenMessages(messages);
  const byId = new Map<string, TMessage>();
  for (const msg of flat) {
    byId.set(msg.messageId, msg);
  }

  const anchor = byId.get(anchorMessageId);
  if (anchor) {
    const chain: TMessage[] = [];
    const visited = new Set<string>();
    let cursor: TMessage | undefined = anchor;
    while (cursor && !visited.has(cursor.messageId)) {
      visited.add(cursor.messageId);
      chain.push(cursor);
      const parentId = cursor.parentMessageId;
      cursor = parentId ? byId.get(parentId) : undefined;
    }
    if (chain.length > 1) {
      return chain.reverse().map(toSnapshot);
    }
  }

  // 2. Try nested tree path traversal (if parentMessageId was absent on tree nodes)
  const treePath = findTreePath(messages, anchorMessageId);
  if (treePath && treePath.length > 1) {
    return treePath.map(toSnapshot);
  }

  // 3. Fallback: slice flat list sequentially up to anchor index
  const idx = flat.findIndex((m) => m.messageId === anchorMessageId);
  if (idx >= 0) {
    return flat.slice(0, idx + 1).map(toSnapshot);
  }

  return flat.map(toSnapshot);
}
