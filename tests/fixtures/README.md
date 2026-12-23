# Offline test fixtures

## What ships with the source

The portable examples exercise chart precision, report layout, cash-flow
formulas, filing extraction, fee terms and saved drafts. The broker template
uses only the public observations in the supplied example. Its source PDF
and original report are excluded.

The notebook rendering tests use a deterministic in-memory case. When
available, the local observation archive also exercises the same display
contract. The installed workspace acceptance requires the original archive.

## What stays local

Vendor responses, provider metadata, downloaded filings, research tasks,
received documents and exported reports are local replay inputs. Keep them
out of Git, even when compressed or placed under this directory. Do not
recreate a missing capture with a simulated response or a live request.

Historical tests validate the source bytes, response hashes, observation
dates, units and request bindings of their own captures. A fresh checkout
can build the App and Skill without them. A passing portable test does not
validate a historical capture, provider permissions or production model quality.

For the working-capital check, the surviving projection contains twelve
observations over two interim periods. Six have a separate source response.
The original task, raw values and complete receipt are required for the
remaining audit. The historical statistical source test likewise requires
its own task.
