"""VOID LEDGER terminal OS (VL-M8).

The persistent Norton-style OS shell and its ten named applications, layered on
top of the headless game/ logic and the inherited MARKET sim. The shell never
imports game state mutation paths beyond the documented action functions; every
app is a read-mostly view with a few keyboard-completable actions.
"""
