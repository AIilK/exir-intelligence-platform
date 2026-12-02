export const isRahkaranOnline = (customer: { name: string }) =>
  customer.name.replaceAll("ي", "ی").includes("اینترنت");

export function rahkaranOnlineBalance(source?: { customers: { name: string; balance_rial: number }[] }) {
  return (source?.customers || []).filter(isRahkaranOnline).reduce((total, row) => total + row.balance_rial, 0);
}

export function splitKaramadBalance<T extends { branch_name: string; balance_rial: number }>(source?: { branches: T[] }) {
  const chainBranches = source?.branches.filter((branch) =>
    branch.branch_name.replaceAll("ي", "ی").replace(/[\s‌]+/g, " ").trim() === "زنجیره ای") || [];
  const chainBalance = chainBranches.reduce((total, branch) => total + branch.balance_rial, 0);
  const onlineBranches = source?.branches.filter((branch) =>
    branch.branch_name.replaceAll("ي", "ی").replace(/[\s‌]+/g, " ").trim() === "اینترنتی") || [];
  const onlineBalance = onlineBranches.reduce((total, branch) => total + branch.balance_rial, 0);
  return { chainBranches, chainBalance, onlineBranches, onlineBalance };
}
