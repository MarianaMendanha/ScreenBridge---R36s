# Melhorias (Sistema > Melhorias) — referência visual

- `capas/`: capas originais desenhadas para os Pokémon de 3DS (SVG + PNG 880x600, formato deitado). Cena original, sem personagens, Poké Bola ou logos. Gerar de novo: `python3 gerar_capas.py`.
- `telas/`: mockups 640x480 (para baixar, feito, atualizar, jogo que a pessoa não tem em cinza).
- Na página de 3DS, as capas dos pares (X/Y, Sun/Moon, Ultra Sun/Ultra Moon, Omega Ruby/Alpha Sapphire) alternam com fade a cada ~2 s. Sempre essas capas, nunca as do console. Jogo que a pessoa não tem: cinza (grayscale, brilho 0.7, opacidade 0.6).
- Instalado: botão vira "Feito · versão X" e trava; libera "Atualizar" só quando houver versão nova. Desfazer no Y.
- Título e texto alinhados à esquerda; botão e tamanho centralizados embaixo deles. Tudo centralizado na vertical da caixa de baixo.
- Trocar de melhoria (direcional para os lados) usa o mesmo arraste do menu: a página atual desliza para fora e a próxima entra.
- Páginas de um jogo só (Stardew Valley, Dragon's Crown, Pokémon Stadium) usam um banner largo 880x300 (banner-*.png), cena original com o nome do jogo e o sistema.
- Sem nenhum jogo da melhoria no console: capas todas em cinza, botão desativado (cinza, sem ação no A, some do rodapé) e aviso amarelo "Você não tem nenhum desses jogos no console". Ver telas/4-3ds-sem-jogo.png.
- Animal Crossing: banner-animal-crossing.png (New Leaf, 3DS, verão) e banner-animal-crossing-gc.png (GameCube, outono). Páginas separadas.
