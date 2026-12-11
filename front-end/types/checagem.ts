import type { ReenvioLiberado } from "@/types/process";

export type StatusDocumento = "pendente" | "aprovado" | "rejeitado";

export type DocumentoChecagem = {
  id: string;
  clinicName?: string;
  cpf: string;
  paciente: string;
  dataUpload: string;
  dataPrevisaoLiberacao?: string;
  dataProcessamento?: string;
  status: StatusDocumento;
  motivoRejeicao?: string;
  approvalReason?: string; // Justificativa para aprovação manual (quando IA rejeitou)
  examesFaltantes: number;
  examesExtras: number;
  documentoUrl?: string;
  decisaoIA?: 'approved' | 'rejected'; // Indica se IA aprovou ou rejeitou (antes de revisão humana)
  submittedBy?: string; // Email do usuário que enviou
  reenvio?: ReenvioLiberado | null; // Prontuário já liberado ou em revisão: vira a tag
  liberadoPeloMl?: boolean; // O ML_Exams liberou logo após o envio: tag "Liberado pelo ML" e aprovar sem ir ao médico
};

export type AcaoChecagem = "aprovar" | "rejeitar";
