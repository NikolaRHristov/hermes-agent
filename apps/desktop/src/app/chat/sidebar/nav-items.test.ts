import { describe, expect, it } from 'vitest'

import { HIDDEN_NAV_IDS, SIDEBAR_NAV } from './nav-items'

// The sidebar of this build is a session navigator: a way to start a chat plus
// the Pinned and Projects sections. The page rows live on as routes (URL,
// command palette) but must not render a nav entry. This pins that contract so
// a row cannot quietly come back, and so `new-session` - the sidebar's only way
// to start a chat - cannot be swept into the hidden set.
describe('hidden sidebar nav rows', () => {
  const hiddenBuiltIns = ['capabilities', 'messaging', 'inbox', 'artifacts', 'cron']

  it.each(hiddenBuiltIns)('keeps the %s page row off the sidebar', id => {
    expect(SIDEBAR_NAV.some(item => item.id === id)).toBe(true)
    expect(HIDDEN_NAV_IDS.has(id)).toBe(true)
  })

  it('keeps the new-session action', () => {
    expect(SIDEBAR_NAV.some(item => item.id === 'new-session')).toBe(true)
    expect(HIDDEN_NAV_IDS.has('new-session')).toBe(false)
  })

  it('leaves the kanban plugin row available to its own switch', () => {
    // `ctx.register` namespaces a contribution to `${pluginId}:${id}`; the
    // built-in kanban plugin registers its nav row as `nav` under `kanban`.
    // That row is gated by the plugin's enable switch, not by this filter.
    expect(HIDDEN_NAV_IDS.has('kanban:nav')).toBe(false)
  })

  it('leaves no other built-in row hidden', () => {
    expect(SIDEBAR_NAV.filter(item => HIDDEN_NAV_IDS.has(item.id)).map(item => item.id)).toEqual(hiddenBuiltIns)
  })
})
