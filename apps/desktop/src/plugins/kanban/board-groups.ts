/**
 * Workspace grouping + recency ordering for the board list.
 *
 * A board is scoped to a workspace folder through `default_workdir` (mirrored
 * from its project's primary repo), so the switcher can show one group per
 * folder instead of making the operator rename every board to `Project: ...` by
 * hand. Within a group the newest work floats to the top: `last_activity_at`
 * (newest task/event, or the board's own file mtime) wins, and `created_at`
 * breaks ties for a board that has never been touched since it was made.
 */

import type { BoardMeta } from './types'

/** Group key for boards with no workspace folder (scratch sandboxes). */
export const NO_WORKSPACE_GROUP = ''

export interface BoardGroup {
  /** Folder identity - the backend's resolved path, so two spellings of one
   *  folder share a group. `NO_WORKSPACE_GROUP` for the catch-all. */
  key: string
  /** Folder basename - the header text. Empty for the catch-all (i18n fills it). */
  label: string
  /** Shortest stored spelling of the folder, shown muted beside the label so
   *  two folders with the same basename stay distinguishable. */
  path: string
  boards: BoardMeta[]
}

/** Trailing slashes never split a folder into two groups. */
const normalisePath = (path?: null | string) => (path ?? '').trim().replace(/\/+$/, '')

/**
 * Identity of the folder a board works in. The backend resolves symlinks into
 * `workspace_group`, so two boards that spell the same folder differently
 * (a home-directory symlink to a mounted volume, say) still group together;
 * older backends fall back to the stored path.
 */
export const boardWorkspaceKey = (board: BoardMeta) =>
  normalisePath(board.workspace_group) || normalisePath(board.default_workdir)

/** Newest evidence of life on the board; 0 when the backend predates both stamps. */
export const boardRecency = (board: BoardMeta) =>
  Math.max(board.last_activity_at ?? 0, board.created_at ?? 0)

/**
 * Newest first. Equal recency keeps the incoming order (`Array#sort` is
 * stable), so a list the backend already ordered by name - or the user by pin
 * time - does not shuffle for boards that carry no stamps.
 */
export const sortBoardsByRecency = (boards: BoardMeta[]) =>
  [...boards].sort((a, b) => boardRecency(b) - boardRecency(a))

/** Folder basename, POSIX or Windows separators. */
const folderName = (path: string) => {
  const parts = path.split(/[\\/]/).filter(Boolean)

  return parts[parts.length - 1] ?? path
}

/** The friendliest spelling of one folder: shortest wins, then alphabetical. */
const shortestPath = (paths: string[]) =>
  [...paths].sort((a, b) => a.length - b.length || a.localeCompare(b))[0] ?? ''

/**
 * One group per workspace folder, groups newest-first, boards within a group
 * newest-first. The catch-all group (no workspace) always sorts last so real
 * folders never get pushed below the fold by an active scratch board.
 */
export function groupBoardsByWorkspace(boards: BoardMeta[]): BoardGroup[] {
  const groups = new Map<string, BoardGroup>()

  for (const board of boards) {
    const key = boardWorkspaceKey(board) || NO_WORKSPACE_GROUP
    let group = groups.get(key)

    if (!group) {
      group = { boards: [], key, label: '', path: '' }
      groups.set(key, group)
    }

    group.boards.push(board)
  }

  for (const group of groups.values()) {
    group.boards = sortBoardsByRecency(group.boards)
    group.path = shortestPath(
      group.boards.map(board => normalisePath(board.default_workdir)).filter(Boolean)
    )
    group.label = group.path ? folderName(group.path) : ''
  }

  const newest = (group: BoardGroup) => Math.max(0, ...group.boards.map(boardRecency))

  return [...groups.values()].sort((a, b) => {
    if (!a.key !== !b.key) {
      return a.key ? -1 : 1
    }

    return newest(b) - newest(a) || a.label.localeCompare(b.label)
  })
}
