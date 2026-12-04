import { Button, Tip, useValue } from '@hermes/plugin-sdk'

import { $boardSlug, $pinnedBoards } from './api'
import { sortBoardsByRecency } from './board-groups'
import type { BoardMeta } from './types'
import { useKanban } from './ui'

/** One-click tabs for pinned boards, beside the switcher. The strip follows the
 *  same rule as the switcher's list - newest activity first - so a pinned board
 *  needs no manual maintenance; selection only changes on click. Pins for
 *  boards that no longer exist stay stored but hidden, so a board that comes
 *  back keeps its pin. */
export function PinnedBoardTabs({
  boards,
  currentSlug,
  serverCurrent
}: {
  boards: BoardMeta[]
  currentSlug: string
  serverCurrent: string
}) {
  const k = useKanban()
  const pinned = useValue($pinnedBoards)
  // `flatMap` keeps the pin order for boards with equal recency; the sort then
  // lifts the ones with newer work to the front.
  const visible = sortBoardsByRecency(pinned.flatMap(slug => boards.filter(meta => meta.slug === slug)))

  if (!visible.length) {
    return null
  }

  return (
    <div aria-label={k.pinnedBoards} className="flex min-w-0 items-center gap-1 overflow-x-auto" role="group">
      {visible.map(board => (
        <Tip key={board.slug} label={k.pinnedBoardsHint}>
          <Button
            aria-pressed={board.slug === currentSlug}
            className="max-w-36"
            onClick={() => $boardSlug.set(board.slug === serverCurrent ? '' : board.slug)}
            size="xs"
            variant={board.slug === currentSlug ? 'secondary' : 'ghost'}
          >
            <span className="truncate">{board.name || board.slug}</span>
          </Button>
        </Tip>
      ))}
    </div>
  )
}
