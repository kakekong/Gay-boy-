# Working notes for this repo

## UI rule: every figure opens the data behind it

Asked for by the owner (Dec 2026). Apply it to every screen built or changed from now on.

- **Anything that shows a number or a summary can be clicked**: dashboard tiles, KPI cards, chart bars, table cells, names in a table, counters on cards.
- **Clicking opens the rows that make up that number, and they add up to it.** If a tile says "Rp 1,2 M won this month · 12 jobs", the page it opens lists those 12 jobs and its total reads Rp 1,2 M.
  - Never send the user to a general list that shows something else (all projects, all invoices) and leave them to filter it by hand.
- **Work out the figure and its rows in one place on the backend**, and make the figure the total of the rows. Don't compute them twice.
  - See `backend/app/api/v1/endpoints/role_dashboards.py`: `_director_facts` builds the lists, and `_headline` totals them.
  - Add a test that the rows add up to the figure; see `backend/tests/e2e/test_role_dashboards.py`.
- **A person's name in a table opens that person's page.** Their page shows the same figures as their row, with the rows behind each figure.
- **The page you land on keeps the context of the click**: the right tab, month or filter is set from the URL (e.g. `/cockpit/won?period=2026-11`, `/cockpit/rep/<id>?tab=going-cold`), so the link can be shared and Back works.
- **Make it look clickable**: an arrow on the tile, hover state, links in brand colour. Tables scroll inside their own box on a phone.
