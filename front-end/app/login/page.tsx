"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { signIn, useSession } from "next-auth/react";
import Image from "next/image";
import { RiGoogleFill } from "@remixicon/react";
import Link from "next/link";
import { Loader2 } from "lucide-react";
import { useRouter } from "next/navigation";
import { papeisDoUsuario } from "@/hooks/usePermissions";
import { CONDUTA_MEDICA_VISIVEL } from "@/lib/conduta-medica";

export default function LoginPage() {
  const [isLoading, setIsLoading] = useState(false);
  const { data: session, status } = useSession();
  const router = useRouter();

  useEffect(() => {
    if (status !== "authenticated") return;
    // Mesma ordem do papel principal (ADMIN > MANAGER > CHECKER > CURATOR > MEDICO >
    // SENDER): quem tem ADMIN ou MANAGER cai no envio, como antes, e o
    // CHECKER + SENDER cai na checagem.
    const papeis = papeisDoUsuario(session?.user);
    const role = papeis[0];
    if (role === "CHECKER") {
      router.replace("/checagem");
    } else if (role === "CURATOR") {
      router.replace("/admin/exames");
    } else if (role === "MEDICO" && CONDUTA_MEDICA_VISIVEL) {
      router.replace("/medico");
    } else if (role === "AUDITOR") {
      // Somente leitura (STC-1374): não envia nada, então começa pela Checagem.
      router.replace("/checagem");
    } else if (role === "VIEWER") {
      // Principal VIEWER = só o Visualizador: a única tela dele é o dashboard.
      router.replace("/dashboard");
    } else {
      router.replace("/anexar-prontuario");
    }
  }, [session, status, router]);

  const handleSignIn = async () => {
    setIsLoading(true);
    try {
      await signIn("google", { callbackUrl: "/login" });
    } catch (error) {
      console.error("Login error:", error);
      setIsLoading(false);
    }
  };

  return (
    <div className="container relative grid h-screen flex-col items-center justify-center lg:max-w-none lg:grid-cols-2 lg:px-0 bg-[#F3F3F3]">
      <div className="relative hidden h-full flex-col bg-muted p-10 text-white dark:border-r lg:flex">
        <div className="absolute inset-0 bg-sidebar" />
        <div className="relative z-20 flex flex-col items-start text-lg font-medium">
          <Image
            src="/logo.png"
            alt="Logo"
            width={220}
            height={100}
            className="object-contain"
          />

          <h1 className="mt-16 text-4xl font-medium tracking-tight">
            <span className="font-semibold">Prontu<span className="font-bold">AI</span></span> - A Inteligência Artificial da BR MED.
          </h1>
          <h1 className="mt-4 text-xl font-light">Analise seus prontuários de forma automatizada e segura.</h1>
          
      </div>

        
        <div className="relative z-20 mt-auto">
          <blockquote className="space-y-2">
            <p className="text-lg">
              “Esta ferramenta de IA me ajudou a economizar inúmeras horas de
              trabalho me permitiu focar no que realmente importa.&quot;
            </p>
            <footer className="text-sm">Técnica de enfermagem</footer>
          </blockquote>
        </div>
      </div>

      
      <div className="lg:p-8">
        <div className="mx-auto flex w-full flex-col justify-center space-y-6 sm:w-[350px]">
          <div className="flex flex-col space-y-2 text-center">
            <h1 className="text-5xl font-medium tracking-tight m-4">
              Prontu<span className="font-bold text-cyan-800">AI</span>
              <br /> 
            </h1>
            <span className="font-medium text-">A Inteligência Artificial da <span className="font-semibold" >BR MED</span>.</span>
            <p className="text-sm text-muted-foreground mt-4">
              Faça login com sua conta Google Corporativa para continuar.
            </p>
          </div>
          <Button
            onClick={handleSignIn}
            disabled={isLoading}
            className="
              w-full max-w-xs mx-auto
              px-4 py-2
              text-sm font-medium text-white
              bg-[#007891] border border-transparent rounded-md shadow-sm
              hover:bg-[#007891]/90
              focus:outline-none focus:ring-2 focus:ring-offset-2 focus:ring-blue-500
              mt-4
              sm:w-full
              disabled:opacity-50 disabled:cursor-not-allowed
            "
          >
            {isLoading ? (
              <>
                <Loader2 className="w-4 h-4 mr-2 animate-spin" />
                Autenticando...
              </>
            ) : (
              <>
                <RiGoogleFill className="w-4 h-4 mr-2" />
                Entrar com o Google
              </>
            )}
          </Button>
          <p className="px-8 text-center text-sm text-muted-foreground">
            Ao clicar em continuar, você concorda com nossos{" "}
            <Link
              href="/"
              className="underline underline-offset-4 hover:text-primary"
            >
              Termos de Serviço
            </Link>{" "}
            e{" "}
            <Link
              href="/"
              className="underline underline-offset-4 hover:text-primary"
            >
              Política de Privacidade
            </Link>
            .
          </p>
          <Link
            href="/docs"
            className="text-xs font-medium text-cyan-800 hover:text-cyan-700 underline-offset-4 text-center"
          >
            Acessar guia de uso
          </Link>
        </div>
      </div>
    </div>
  );
}
