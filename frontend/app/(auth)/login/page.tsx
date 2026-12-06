'use client'

import Link from '@/lib/link'
import { useTranslations } from '@/lib/i18n'
import { Card, CardContent, CardDescription, CardFooter, CardHeader, CardTitle } from '@/components/ui/card'
import { LoginForm } from './_components'
import { LoginRedirect } from './_components/login-redirect'

export default function LoginPage() {
  const t = useTranslations('auth')

  return (
    <Card className="[.auth-layout-split_&]:bg-transparent [.auth-layout-split_&]:shadow-none [.auth-layout-split_&]:ring-0">
      <LoginRedirect />
      <CardHeader className="text-center">
        <CardTitle className="text-2xl">{t('loginTitle')}</CardTitle>
        <CardDescription>{t('loginDescription')}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <LoginForm />
      </CardContent>
      <CardFooter className="justify-center">
        <p className="text-sm text-muted-foreground">
          {t('noAccount')}{' '}
          <Link href="/register" className="text-primary hover:underline">
            {t('register')}
          </Link>
        </p>
      </CardFooter>
    </Card>
  )
}
