import { Component, computed, inject } from '@angular/core';
import { Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';

import { Auth, Toasts } from './api';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  templateUrl: './app.html',
})
export class App {
  protected auth = inject(Auth);
  protected toasts = inject(Toasts);
  private router = inject(Router);

  protected initiales = computed(() => {
    const nom = this.auth.utilisateur()?.nom || '?';
    return nom
      .split(/\s+/)
      .map((m) => m[0])
      .join('')
      .slice(0, 2)
      .toUpperCase();
  });
  protected role = computed(() => {
    const u = this.auth.utilisateur();
    if (!u?.connecte) return '';
    if (u.niveau_operateur) return `Opérateur niveau ${u.niveau_operateur}`;
    return u.admin ? 'Administrateur' : 'Utilisateur';
  });

  constructor() {
    this.auth.charger();
  }

  async deconnexion() {
    await this.auth.deconnexion();
    this.toasts.afficher('Vous êtes déconnecté.', 'vert');
    this.router.navigateByUrl('/');
  }
}
