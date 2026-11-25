# Start page views

## Sub-features

- The ticket list, grouped by team when the tracker has teams.
- The Group and Sprint selectors, from the tracker's views.
- The list age line ("N tickets · read just now") and the Refresh button.

## How to get to it (user POV)

Open the lab's Start page.
The selectors sit above the list under "Pick a ticket".

## Driving it with chrome-devtools-axi

`run.sh lab axi` opens the page and waits for tickets.
It checks that the number in the age line equals the number of ticket rows, selects the first group and checks the list did not grow, clears the group, clicks Refresh and waits for "read just now", then asserts the page logged no console errors.
The selects are `#view-group` and `#view-sprint`.
Ticket rows are `input[name=ticket]`.

## Gotchas

- A cold list is slow on a real tracker, so waits are long.
- The sprint selector is not driven, because the lab's default sprint decides what is offered and switching it is a tracker-side change in what you demo.
- Refresh makes the service read the tracker again.
  It changes nothing in the tracker.
