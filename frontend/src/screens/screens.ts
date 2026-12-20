export type ScreenId = 'home' | 'library' | 'workspaces' | 'models' | 'privacy' | 'settings';

export type ScreenDefinition = {
  id: ScreenId;
  label: string;
  /** Écran encore simulé : aucune donnée ni API réelle derrière. */
  demoOnly: boolean;
  summary: string;
};

export const SCREENS: ScreenDefinition[] = [
  { id: 'home', label: 'Accueil', demoOnly: false, summary: 'Conversation de démonstration.' },
  { id: 'library', label: 'Bibliothèque', demoOnly: true, summary: 'Aucun import n’est connecté dans cette tranche.' },
  { id: 'workspaces', label: 'Espaces de travail', demoOnly: true, summary: 'Espaces fictifs, sans persistance.' },
  { id: 'models', label: 'Modèles', demoOnly: true, summary: 'Aucun moteur n’est connecté ni sélectionnable.' },
  { id: 'privacy', label: 'Confidentialité', demoOnly: true, summary: 'Statut local ou distant : inconnu, faute d’attestation du backend.' },
  { id: 'settings', label: 'Paramètres', demoOnly: true, summary: 'Seule l’apparence est réellement active.' },
];
