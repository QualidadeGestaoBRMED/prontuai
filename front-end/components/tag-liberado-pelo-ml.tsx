import { Badge } from "@/components/ui/badge"

/** O ML_Exams liberou o documento logo após o envio: na Checagem, pode ser aprovado sem encaminhar ao médico. */
export function TagLiberadoPeloMl() {
  return (
    <Badge
      variant="outline"
      className="border-sky-300 bg-sky-50 text-sky-700"
      title="A sugestão do ML é Liberado: dá para aprovar sem encaminhar ao médico"
    >
      Liberado pelo ML
    </Badge>
  )
}
