import { Routes } from '@angular/router';

export const routes: Routes = [
  {
    path: '',
    title: 'Tableau de bord · ColdChain',
    loadComponent: () => import('./pages/tableau-de-bord').then((m) => m.TableauDeBord),
  },
  {
    path: 'journal',
    title: 'Journal des incidents · ColdChain',
    loadComponent: () => import('./pages/journal').then((m) => m.Journal),
    data: { archives: false },
  },
  {
    path: 'historique',
    title: 'Historique des incidents · ColdChain',
    loadComponent: () => import('./pages/journal').then((m) => m.Journal),
    data: { archives: true },
  },
  {
    path: 'journal/:id',
    title: 'Incident · ColdChain',
    loadComponent: () => import('./pages/incident').then((m) => m.IncidentPage),
  },
  {
    path: 'connexion',
    title: 'Connexion · ColdChain',
    loadComponent: () => import('./pages/connexion').then((m) => m.Connexion),
  },
  { path: '**', redirectTo: '' },
];
