import { useEffect, useState } from 'react';
import { Cloud, Copy, Monitor, Pencil, Plus, Trash2 } from 'lucide-react';
import { api } from '../api.js';
import { Busca, Modal, Pagina, hora, usePolling } from '../comum.jsx';

const PROVEDORES = {
  windows: { nome: 'Windows', icone: Monitor, texto: 'Gerenciador de Credenciais de cada runner. O worker de cada VM grava a senha no cofre do usuário do serviço.' },
  azure: { nome: 'Azure Key Vault', icone: Cloud, texto: 'Fica no Key Vault da empresa. Os robôs leem de lá com a identidade da VM (ou da aplicação).' },
};

export default function Credenciais({ avisar }) {
  const [lista, setLista] = useState([]);
  const [provedores, setProvedores] = useState(null);
  const [busca, setBusca] = useState('');
  const [editando, setEditando] = useState(null); // null = fechado, {} = nova, credencial = editar

  const carregar = () => api.credenciais().then(setLista).catch((e) => avisar(e.message, 'erro'));
  usePolling(carregar, 15000);
  useEffect(() => { api.provedoresCredencial().then(setProvedores).catch((e) => avisar(e.message, 'erro')); }, []);

  const termo = busca.toLowerCase();
  const visiveis = lista.filter((c) => !termo || `${c.nome} ${c.usuario || ''} ${c.descricao || ''}`.toLowerCase().includes(termo));

  async function excluir(c) {
    const onde = c.provedor === 'azure' ? 'O segredo vai para a lixeira do Key Vault.' : 'Cada runner apaga a cópia local na próxima sincronização.';
    if (!confirm(`Excluir a credencial ${c.nome}?\n\n${onde}\nRobôs que usam esse nome vão falhar.`)) return;
    try {
      const r = await api.excluirCredencial(c.id);
      avisar(r.aviso || `Credencial ${c.nome} excluída`, r.aviso ? 'erro' : undefined);
      carregar();
    } catch (e) { avisar(e.message, 'erro'); }
  }

  return (
    <Pagina trilha="Credenciais" acoes={<>
      <Busca valor={busca} onChange={setBusca} />
      <button className="btn btn-verde" onClick={() => setEditando({})}><Plus size={16} /> Adicionar</button>
    </>}>
      {provedores && !provedores.windows.disponivel && !provedores.azure.disponivel && (
        <div className="faixa-erro">Nenhum provedor configurado na API. Windows: {provedores.windows.motivo}. Azure: {provedores.azure.motivo}.</div>
      )}
      <table>
        <thead>
          <tr><th>Nome</th><th>Onde fica</th><th>Usuário</th><th>Descrição</th><th>Situação nos runners</th><th>Alterada em</th><th></th></tr>
        </thead>
        <tbody>
          {visiveis.map((c) => {
            const P = PROVEDORES[c.provedor];
            return (
              <tr key={c.id}>
                <td className="destaque">{c.nome}</td>
                <td><span className={`cred-provedor ${c.provedor}`}><P.icone size={14} /> {P.nome}</span></td>
                <td>{c.usuario || <span className="dica">—</span>}</td>
                <td>{c.descricao || <span className="dica">—</span>}</td>
                <td><SituacaoRunners c={c} /></td>
                <td>{hora(c.atualizado_em)}{c.atualizado_por && <div className="dica">{c.atualizado_por}</div>}</td>
                <td className="acoes">
                  <button className="icone-btn azul" title="Editar" onClick={() => setEditando(c)}><Pencil size={17} /></button>
                  <button className="icone-btn vermelho" title="Excluir" onClick={() => excluir(c)}><Trash2 size={17} /></button>
                </td>
              </tr>
            );
          })}
          {!visiveis.length && <tr><td colSpan="7" className="vazio">Nenhuma credencial</td></tr>}
        </tbody>
      </table>

      {editando && (
        <CredencialModal cred={editando} provedores={provedores} avisar={avisar}
                         onFechar={() => setEditando(null)} onSalvo={() => { setEditando(null); carregar(); }} />
      )}
    </Pagina>
  );
}

function SituacaoRunners({ c }) {
  if (c.provedor === 'azure') return <span className="dica">Lida do Key Vault na hora</span>;
  if (!c.runners.length) return <span className="dica">Aguardando os workers…</span>;
  return (
    <div className="cred-runners">
      {c.runners.map((r) => {
        const cls = r.erro ? 'erro' : r.atualizado ? 'ok' : 'pendente';
        const titulo = r.erro || (r.atualizado ? `Gravada · verificada ${hora(r.sincronizado_em)}` : 'Versão antiga: atualiza na próxima sincronização');
        return <span key={r.worker} className={`cred-runner ${cls}`} title={titulo}>{r.worker}</span>;
      })}
    </div>
  );
}

function CredencialModal({ cred, provedores, avisar, onFechar, onSalvo }) {
  const nova = !cred.id;
  const padrao = cred.provedor || (provedores?.windows.disponivel ? 'windows' : provedores?.azure.disponivel ? 'azure' : 'windows');
  const [f, setF] = useState({ nome: cred.nome || '', provedor: padrao, usuario: cred.usuario || '', senha: '', descricao: cred.descricao || '' });
  const [salvando, setSalvando] = useState(false);
  const set = (k) => (e) => setF({ ...f, [k]: e.target.value });
  const trocouProvedor = !nova && f.provedor !== cred.provedor;
  const precisaSenha = nova || trocouProvedor;

  const erro = nova && !/^[A-Za-z0-9][A-Za-z0-9-]{1,59}$/.test(f.nome) ? 'Nome: 2 a 60 caracteres, só letras, números e hífen'
    : provedores && !provedores[f.provedor].disponivel ? `${PROVEDORES[f.provedor].nome} indisponível: ${provedores[f.provedor].motivo}`
    : precisaSenha && !f.senha ? (trocouProvedor ? 'Ao trocar de provedor, informe a senha de novo' : 'Informe a senha')
    : null;

  const exemplo = `from orq_credenciais import obter_credencial\n\ncred = obter_credencial("${f.nome || 'NOME'}")\nlogin(cred.usuario, cred.senha)`;

  async function salvar(e) {
    e.preventDefault();
    setSalvando(true);
    const dados = { provedor: f.provedor, usuario: f.usuario, descricao: f.descricao, senha: f.senha || undefined };
    try {
      if (nova) await api.criarCredencial({ ...dados, nome: f.nome });
      else await api.salvarCredencial(cred.id, dados);
      avisar(nova ? `Credencial ${f.nome} criada` : `Credencial ${cred.nome} atualizada`);
      onSalvo();
    } catch (err) { avisar(err.message, 'erro'); }
    finally { setSalvando(false); }
  }

  return (
    <Modal titulo={nova ? 'Nova credencial' : `Editar ${cred.nome}`} onFechar={onFechar} pequeno>
      <form className="form" onSubmit={salvar} autoComplete="off">
        <label>Nome
          <input value={f.nome} disabled={!nova} autoFocus={nova} placeholder="ex.: SAP-PRD"
                 onChange={(e) => setF({ ...f, nome: e.target.value.trim() })} />
          <span className="dica">É o nome que o robô usa para buscar. Não pode ser trocado depois.</span>
        </label>

        <div className="campo">
          <span className="campo-rotulo">Onde guardar a senha</span>
          <div className="cred-opcoes">
            {Object.entries(PROVEDORES).map(([id, P]) => {
              const indisponivel = provedores && !provedores[id].disponivel;
              return (
                <button type="button" key={id} disabled={indisponivel}
                        className={`cred-opcao ${f.provedor === id ? 'marcada' : ''}`}
                        title={indisponivel ? provedores[id].motivo : ''}
                        onClick={() => setF({ ...f, provedor: id })}>
                  <P.icone size={20} />
                  <b>{P.nome}</b>
                  <span>{indisponivel ? `Indisponível: ${provedores[id].motivo}` : P.texto}</span>
                </button>
              );
            })}
          </div>
        </div>

        <label>Usuário<input value={f.usuario} onChange={set('usuario')} placeholder="login usado pelo robô" autoComplete="off" /></label>
        <label>{precisaSenha ? 'Senha' : 'Nova senha'}
          <input type="password" value={f.senha} onChange={set('senha')} autoComplete="new-password"
                 placeholder={precisaSenha ? '' : 'deixe vazio para manter a atual'} />
          <span className="dica">A senha não é exibida de novo nem volta para a tela.</span>
        </label>
        <label>Descrição<input value={f.descricao} onChange={set('descricao')} placeholder="opcional: para que serve, quem é o dono" /></label>

        <div className="previa-json">
          <span className="campo-rotulo">No robô</span>
          <pre>{exemplo}</pre>
          <button type="button" className="btn-link" onClick={() => navigator.clipboard?.writeText(exemplo).then(() => avisar('Código copiado'))}>
            <Copy size={13} /> Copiar
          </button>
        </div>

        {erro && (nova ? f.nome || f.senha : true) && <div className="erro-campo">{erro}</div>}
        <div className="botoes">
          <button type="button" className="btn btn-perigo" onClick={onFechar}>Cancelar</button>
          <button className="btn" disabled={!!erro || salvando}>{salvando ? 'Salvando…' : 'Salvar'}</button>
        </div>
      </form>
    </Modal>
  );
}
