/** Jeton lisible comme ceux du serveur (seul `user_id` compte pour le front), sans signature réelle. `serial` : rotation. */
export const jwt = (user: string, serial = 1): string => `x.${btoa(JSON.stringify({ user_id: user, serial })).replace(/=+$/, "")}.x`;
