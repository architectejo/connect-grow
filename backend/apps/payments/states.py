"""Statuts et transitions autorisées (ADR 0009 §4). Toute autre transition est une erreur de programmation."""

# --- Paiement -----------------------------------------------------------------------------------
INITIATED = 'INITIATED'
PENDING = 'PENDING'
SUCCESSFUL = 'SUCCESSFUL'
FAILED = 'FAILED'
EXPIRED = 'EXPIRED'
CANCELLED = 'CANCELLED'
RECONCILIATION_REQUIRED = 'RECONCILIATION_REQUIRED'

PAYMENT_STATUSES = (INITIATED, PENDING, SUCCESSFUL, FAILED, EXPIRED, CANCELLED, RECONCILIATION_REQUIRED)
FINAL_STATUSES = frozenset({SUCCESSFUL, FAILED, EXPIRED, CANCELLED})
OPEN_STATUSES = (INITIATED, PENDING)

PAYMENT_TRANSITIONS = {
    INITIATED: frozenset({PENDING, SUCCESSFUL, FAILED, CANCELLED, EXPIRED, RECONCILIATION_REQUIRED}),
    PENDING: frozenset({SUCCESSFUL, FAILED, EXPIRED, RECONCILIATION_REQUIRED}),
    RECONCILIATION_REQUIRED: frozenset({SUCCESSFUL, FAILED, EXPIRED}),
    # Un succès fournisseur tardif après un état final négatif ouvre un cas : état « à vérifier », jamais un succès
    # silencieux. `SUCCESSFUL` ne bouge plus.
    FAILED: frozenset({RECONCILIATION_REQUIRED}),
    EXPIRED: frozenset({RECONCILIATION_REQUIRED}),
    CANCELLED: frozenset({RECONCILIATION_REQUIRED}),
    SUCCESSFUL: frozenset(),
}

# --- Remboursement (objet distinct du paiement : règle 8) ------------------------------------------------
R_REQUESTED = 'REQUESTED'
R_APPROVED = 'APPROVED'
R_SUBMITTED = 'SUBMITTED'
R_REFUNDED = 'REFUNDED'
R_FAILED = 'FAILED'
R_REJECTED = 'REJECTED'
R_CANCELLED = 'CANCELLED'

# Motifs admis pour une demande de remboursement du personnel : liste fermée (aucun texte libre dans le journal ni les exports).
STAFF_REFUND_REASONS = ('duplicate', 'service_not_rendered', 'event_cancelled', 'customer_request', 'error', 'fraud', 'other')
REFUND_STATUSES = (R_REQUESTED, R_APPROVED, R_SUBMITTED, R_REFUNDED, R_FAILED, R_REJECTED, R_CANCELLED)
# Demandes ouvertes, pas encore confirmées par le fournisseur (ni remboursées, ni abandonnées).
REFUND_PENDING = (R_REQUESTED, R_APPROVED, R_SUBMITTED)
# Statuts qui comptent dans le plafond cumulé (un remboursement échoué, rejeté ou annulé libère le plafond).
REFUND_COUNTED = (*REFUND_PENDING, R_REFUNDED)
REFUND_TRANSITIONS = {
    R_REQUESTED: frozenset({R_APPROVED, R_REJECTED, R_CANCELLED}),
    # APPROVED -> REFUNDED : confirmation signée reçue avant l'enregistrement de la transmission (règle 7).
    R_APPROVED: frozenset({R_SUBMITTED, R_REFUNDED, R_FAILED}),
    R_SUBMITTED: frozenset({R_REFUNDED, R_FAILED}),
    R_REFUNDED: frozenset(),
    R_FAILED: frozenset(),
    R_REJECTED: frozenset(),
    R_CANCELLED: frozenset(),
}

# --- Objets payés (déclarés par leurs modules ; `payments` n'en connaît pas le sens) ------------------------------
PURPOSE_PLAN = 'plan'
PURPOSE_PROMOTION = 'promotion'
PURPOSES = (PURPOSE_PLAN, PURPOSE_PROMOTION, 'ticket', 'subscription', 'donation')
# Fonds destinés à un tiers : refusés tant que le fournisseur ne reverse pas directement (L1-12m).
DIRECT_PAYOUT_PURPOSES = ('ticket', 'subscription', 'donation')
CURRENCIES = ('USD', 'CDF')
METHODS = ('MPESA', 'ORANGE_MONEY', 'AIRTEL_MONEY', 'CARD')
