import { useEffect, useMemo, useState } from 'react';
import { Save, Undo2 } from 'lucide-react';
import { api } from '../api.js';
import { Busca, Pagina } from '../comum.jsx';

const ACOES = [
  ['ver', 'Visualizar', 'Execuções, log, fila e agendamentos do robô'],
  ['executar', 'Executar', 'Executar agora, reexecutar e cancelar'],
  ['agendar', 'Agendar', 'Criar, ativar/desativar e excluir agendamentos'],
];

/** Somente administrador: escolhe um visualizador e marca, robô a robô, o que ele pode fazer. */
export default function Permissoes({ avisar }) {
  const [usuarios, setUsuarios] = useState([]);
  const [uid, setUid] = useState('');
  const [robos, setRobos] = useState(null);       // [{robo_id, robo, ativo, ver, executar, agendar}]
  const [original, setOriginal] = useState('');   // para saber se há alteração não salva
  const [busca, setBusca] = useState('');
  const [salvando, setSalvando] = useState(false);

  useEffect(() => {
    api.usuarios().then((lista) => {
      const vis = lista.filter((u) => u.perfil === 'visualizador');
      setUsuarios(vis);
      if (vis[0]) setUid(String(vis[0].id));
    }).catch((e) => avisar(e.message, 'erro'));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  function carregar(id) {
    setRobos(null);
    api.permissoes(id).then((r) => {
      setRobos(r.robos);
      setOriginal(JSON.stringify(r.robos));
    }).catch((e) => avisar(e.message, 'erro'));
  }
  useEffect(() => { if (uid) carregar(uid); }, [uid]); // eslint-disable-line react-hooks/exhaustive-deps

  const alterado = robos && JSON.stringify(robos) !== original;
  const termo = busca.toLowerCase();
  const visiveis = useMemo(() => (robos || []).filter((r) => !termo || r.robo.toLowerCase().includes(termo)), [robos, termo]);

  // Executar/agendar implicam visualizar; tirar o visualizar tira tudo
  function marcar(robo_id, acao, valor) {
    setRobos((lista) => lista.map((r) => (r.robo_id !== robo_id ? r : ajustar(r, acao, valor))));
  }
  function marcarTodos(acao, valor) {
    const ids = new Set(visiveis.map((r) => r.robo_id));
    setRobos((lista) => lista.map((r) => (ids.has(r.robo_id) ? ajustar(r, acao, valor) : r)));
  }

  async function salvar() {
    setSalvando(true);
    try {
      const r = await api.salvarPermissoes(uid, robos.map(({ robo_id, ver, executar, agendar }) => ({ robo_id, ver, executar, agendar })));
      avisar(`Permissões salvas: ${r.robos} robô(s) liberado(s)`);
      setOriginal(JSON.stringify(robos));
    } catch (e) { avisar(e.message, 'erro'); }
    finally { setSalvando(false); }
  }

  function trocarUsuario(id) {
    if (alterado && !window.confirm('Há alterações não salvas. Trocar de usuário e descartar?')) return;
    setUid(id);
  }

  const usuario = usuarios.find((u) => String(u.id) === uid);
  const total = (acao) => (robos || []).filter((r) => r[acao]).length;

  return (
    <Pagina trilha="Permissões" acoes={<>
      <label className="perm-usuario">
        <span className="dica">Usuário</span>
        <select value={uid} onChange={(e) => trocarUsuario(e.target.value)} disabled={!usuarios.length}>
          {usuarios.map((u) => <option key={u.id} value={u.id}>{u.nome} ({u.login}){u.ativo ? '' : ' — inativo'}</option>)}
        </select>
      </label>
      <Busca valor={busca} onChange={setBusca} placeholder="Pesquisar robô" />
    </>}>
      {!usuarios.length ? (
        <div className="vazio">
          Nenhum usuário com perfil Visualizador. Administradores já veem e fazem tudo; crie um visualizador na tela Usuários.
        </div>
      ) : !robos ? <div className="dica">carregando…</div> : (
        <>
          <p className="dica perm-resumo">
            <b>{usuario?.nome}</b> vê {total('ver')} de {robos.length} robô(s) · executa {total('executar')} · agenda {total('agendar')}.
            Robô sem nenhuma marcação fica invisível para ele.
          </p>
          <div className="tabela-rolagem">
            <table className="perm-tabela">
              <thead>
                <tr>
                  <th>Robô</th>
                  {ACOES.map(([a, rotulo, dica]) => {
                    const todos = visiveis.length > 0 && visiveis.every((r) => r[a]);
                    return (
                      <th key={a} className="perm-col" title={dica}>
                        <label className="perm-todos">
                          <span>{rotulo}</span>
                          <input type="checkbox" checked={todos} onChange={(e) => marcarTodos(a, e.target.checked)}
                                 aria-label={`${rotulo}: marcar todos`} />
                        </label>
                      </th>
                    );
                  })}
                </tr>
              </thead>
              <tbody>
                {visiveis.map((r) => (
                  <tr key={r.robo_id} className={r.ativo ? '' : 'inativo'}>
                    <td className="destaque">{r.robo}{!r.ativo && <span className="dica"> (inativo)</span>}</td>
                    {ACOES.map(([a, rotulo]) => (
                      <td key={a} className="perm-col">
                        <input type="checkbox" checked={!!r[a]} onChange={(e) => marcar(r.robo_id, a, e.target.checked)}
                               aria-label={`${rotulo} ${r.robo}`} />
                      </td>
                    ))}
                  </tr>
                ))}
                {!visiveis.length && <tr><td colSpan={ACOES.length + 1} className="vazio">Nenhum robô encontrado</td></tr>}
              </tbody>
            </table>
          </div>
          <div className="botoes">
            <span className="dica">{alterado ? 'Alterações não salvas' : 'Tudo salvo'}</span>
            <button type="button" className="btn btn-perigo" disabled={!alterado || salvando}
                    onClick={() => setRobos(JSON.parse(original))}><Undo2 size={15} /> Descartar</button>
            <button type="button" className="btn" disabled={!alterado || salvando} onClick={salvar}>
              <Save size={15} /> {salvando ? 'Salvando…' : 'Salvar permissões'}
            </button>
          </div>
        </>
      )}
    </Pagina>
  );
}

// Executar/agendar incluem visualizar; desmarcar visualizar tira tudo
function ajustar(r, acao, valor) {
  if (acao === 'ver') return valor ? { ...r, ver: true } : { ...r, ver: false, executar: false, agendar: false };
  return { ...r, [acao]: valor, ver: valor ? true : r.ver };
}
