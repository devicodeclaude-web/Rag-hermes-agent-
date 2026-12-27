import { describe, expect, it } from 'vitest';
import { createMockConversationService } from '../../src/services/mockConversation';

const service = createMockConversationService();

describe('conversation de démonstration', () => {
  it('rend une réponse et sa source explicitement fictives et déterministes', async () => {
    const reply = await service.ask({ question: 'Où sont mes connaissances ?', scenario: 'answer' });
    expect(reply.kind).toBe('answer');
    if (reply.kind !== 'answer') return;
    expect(reply.text).toContain('démonstration');
    expect(reply.sources).toEqual([{ id: 'demo-1', title: 'Guide Hermes fictif', excerpt: expect.any(String), label: 'Source fictive · aucune recherche réelle', documentId: 'document-demo-1', chunkId: 'fragment-demo-1' }]);
    expect(reply.requestedMode).toBe('auto');
    expect(reply.resolvedMode).toBe('documents');
  });

  it('sépare une abstention de toute source fictive', async () => {
    const reply = await service.ask({ question: 'Inconnue', scenario: 'abstention' });
    expect(reply).toEqual({ kind: 'abstention', text: expect.stringContaining('Abstention de démonstration'), sources: [] });
  });

  it('isole les résultats entre appels et entre instances du service', async () => {
    const first = await service.ask({ question: 'Premier', scenario: 'answer', turn: 1 });
    expect(first.kind).toBe('answer');
    if (first.kind !== 'answer') return;
    first.sources[0]!.title = 'Titre muté';
    first.sources.push({ id: 'ajout', title: 'Source ajoutée', excerpt: 'Mutée', label: 'Mutée' });
    const second = await service.ask({ question: 'Deuxième', scenario: 'answer', turn: 1 });
    const other = await createMockConversationService(0).ask({ question: 'Autre instance', scenario: 'answer', turn: 1 });
    expect(second.kind).toBe('answer');
    expect(other.kind).toBe('answer');
    if (second.kind !== 'answer' || other.kind !== 'answer') return;
    expect(second.sources).toHaveLength(3);
    expect(other.sources).toHaveLength(3);
    expect(second.sources[0]?.title).toBe('Note fictive sur la citation en ligne');
    expect(other.sources[0]?.title).toBe('Note fictive sur la citation en ligne');
  });

  it('ne transforme pas une erreur simulée en abstention', async () => {
    await expect(service.ask({ question: 'Question', scenario: 'error' })).rejects.toThrow('Erreur de démonstration');
  });

  it('annule une réponse en attente sans laisser de résultat périmé', async () => {
    const controller = new AbortController();
    const pending = service.ask({ question: 'Question', scenario: 'answer', signal: controller.signal });
    controller.abort();
    await expect(pending).rejects.toMatchObject({ name: 'AbortError' });
  });
});
