import type { ComponentType } from 'react';
import {
  IconHome,
  IconLibrary,
  IconModels,
  IconPrivacy,
  IconSettings,
  IconWorkspaces,
} from '../components/icons';

export type ScreenId = 'home' | 'library' | 'workspaces' | 'models' | 'privacy' | 'settings';

export type ScreenDefinition = {
  id: ScreenId;
  label: string;
  /** Écran encore simulé : aucune donnée ni API réelle derrière. */
  demoOnly: boolean;
  summary: string;
  /** Icône décorative : le libellé textuel reste le porteur du sens. */
  Icon: ComponentType<{ className?: string }>;
};

export const SCREENS: ScreenDefinition[] = [
  { id: 'home', label: 'Accueil', demoOnly: false, summary: 'Conversation de démonstration.', Icon: IconHome },
  { id: 'library', label: 'Bibliothèque', demoOnly: true, summary: 'Aucun import n’est connecté dans cette tranche.', Icon: IconLibrary },
  { id: 'workspaces', label: 'Espaces de travail', demoOnly: true, summary: 'Espaces fictifs, sans persistance.', Icon: IconWorkspaces },
  { id: 'models', label: 'Modèles', demoOnly: true, summary: 'Aucun moteur n’est connecté ni sélectionnable.', Icon: IconModels },
  { id: 'privacy', label: 'Confidentialité', demoOnly: true, summary: 'Statut local ou distant : inconnu, faute d’attestation du backend.', Icon: IconPrivacy },
  { id: 'settings', label: 'Paramètres', demoOnly: true, summary: 'Seule l’apparence est réellement active.', Icon: IconSettings },
];
