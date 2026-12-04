import { describe, expect, it } from 'vitest'

import { boardRecency, groupBoardsByWorkspace, NO_WORKSPACE_GROUP, sortBoardsByRecency } from './board-groups'
import type { BoardMeta } from './types'

const board = (over: Partial<BoardMeta> & { slug: string }): BoardMeta => ({
  name: over.slug,
  ...over
})

describe('groupBoardsByWorkspace', () => {
  it('groups boards by their workspace folder, newest board first inside each', () => {
    const groups = groupBoardsByWorkspace([
      board({ default_workdir: '/Users/dev/land/', last_activity_at: 100, slug: 'land-old' }),
      board({ default_workdir: '/Users/dev/aphrodite', last_activity_at: 300, slug: 'aph' }),
      board({ default_workdir: '/Users/dev/land', last_activity_at: 200, slug: 'land-new' })
    ])

    expect(groups.map(g => g.label)).toEqual(['aphrodite', 'land'])
    // Trailing slashes never split a folder into two groups.
    expect(groups[1].boards.map(b => b.slug)).toEqual(['land-new', 'land-old'])
    expect(groups[1].path).toBe('/Users/dev/land')
  })

  it('puts the no-workspace catch-all last, however recently it was touched', () => {
    const groups = groupBoardsByWorkspace([
      board({ last_activity_at: 900, slug: 'scratch' }),
      board({ default_workdir: '/Users/dev/land', last_activity_at: 10, slug: 'land' })
    ])

    expect(groups.map(g => g.key)).toEqual(['/Users/dev/land', NO_WORKSPACE_GROUP])
    expect(groups[1].label).toBe('')
  })

  it('falls back to created_at when a board was never touched after creation', () => {
    expect(boardRecency({ created_at: 50, slug: 'a' })).toBe(50)
    expect(boardRecency({ created_at: 50, last_activity_at: 70, slug: 'a' })).toBe(70)
    expect(boardRecency({ slug: 'a' })).toBe(0)
  })

  it('merges two spellings of one folder and shows the shortest', () => {
    const groups = groupBoardsByWorkspace([
      board({
        default_workdir: '/mnt/volumes/projects/land',
        last_activity_at: 1,
        slug: 'mounted',
        workspace_group: '/mnt/volumes/projects/land'
      }),
      board({
        default_workdir: '/srv/land',
        last_activity_at: 2,
        slug: 'shortcut',
        workspace_group: '/mnt/volumes/projects/land'
      })
    ])

    expect(groups).toHaveLength(1)
    expect(groups[0].path).toBe('/srv/land')
    expect(groups[0].label).toBe('land')
    expect(groups[0].boards.map(b => b.slug)).toEqual(['shortcut', 'mounted'])
  })

  it('keeps the incoming order for boards with equal recency', () => {
    const groups = groupBoardsByWorkspace([
      board({ default_workdir: '/repo', last_activity_at: 5, name: 'Zeta', slug: 'z' }),
      board({ default_workdir: '/repo', last_activity_at: 5, name: 'Alpha', slug: 'a' })
    ])

    expect(groups[0].boards.map(b => b.slug)).toEqual(['z', 'a'])
  })
})

describe('sortBoardsByRecency', () => {
  it('orders newest first without mutating the input', () => {
    const input = [board({ last_activity_at: 1, slug: 'old' }), board({ last_activity_at: 9, slug: 'new' })]

    expect(sortBoardsByRecency(input).map(b => b.slug)).toEqual(['new', 'old'])
    expect(input.map(b => b.slug)).toEqual(['old', 'new'])
  })
})
